#!/usr/bin/env python3
"""Load model-specific embedded arXiv Parquet into a ClickHouse cluster.

The loader creates an isolated database/table per embedding model, inserts the
Parquet corpus through the Distributed table, synchronizes replicas, merges each
shard, then builds the dimension-correct HNSW index on every replica.

Examples (from repository root):
  # Existing local 2x2 cluster / MiniLM, inferred as 384 dimensions
  python scripts/load_embedded.py .embeddings/embedding_ab_1_5m/all-minilm_practical/papers --recreate

  # Remote VM cluster / Qwen3, isolated database and 1024-dimensional index
  CLICKHOUSE_HOST=192.168.122.101 \\
  CLICKHOUSE_PASSWORD='...' \\
  CLICKHOUSE_SHARD_PORTS=192.168.122.101:8123,192.168.122.103:8123 \\
  CLICKHOUSE_ALL_NODES=192.168.122.101:8123,192.168.122.102:8123,192.168.122.103:8123,192.168.122.104:8123 \\
  python scripts/load_embedded.py .embeddings/embedding_ab_1_5m/qwen3_practical/papers \\
    --database arxiv_qwen3 --dimension 1024 --recreate

Set CLICKHOUSE_QUERY_NODE=<keeper-vm-ip>:8123 to also create the Distributed table on
the data-less query node that LangGraph connects to.
"""

import argparse
import glob
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import clickhouse_connect
import pyarrow.compute as pc
import pyarrow.parquet as pq

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLUSTER = os.getenv("CLICKHOUSE_CLUSTER", "comp6321_cluster")
HOST = os.getenv("CLICKHOUSE_HOST", "127.0.0.1")
PASSWORD = os.getenv("CLICKHOUSE_PASSWORD", "clickhouse")
DATABASE = os.getenv("CLICKHOUSE_DATABASE", "arxiv")
TABLE = os.getenv("CLICKHOUSE_TABLE", "papers")
COLUMNS = ["arxiv_id", "title", "abstract", "categories", "published", "embedding"]
DDL = {"distributed_ddl_task_timeout": 600, "allow_experimental_vector_similarity_index": 1}


def parse_endpoints(value, fallback_ports):
    """Parse comma-separated host:port endpoints; default to HOST plus ports."""
    if value:
        endpoints = []
        for item in value.split(","):
            item = item.strip()
            if not item:
                continue
            host, separator, port = item.rpartition(":")
            if not separator or not host or not port.isdigit():
                raise ValueError(f"Invalid endpoint {item!r}; expected host:port")
            endpoints.append((host, int(port)))
        if not endpoints:
            raise ValueError("Endpoint list is empty")
        return endpoints
    return [(HOST, port) for port in fallback_ports]


# Optional data-less ClickHouse node (the keeper VM) that clients query through.
# When set, recreate() also creates the Distributed table there.
QUERY_NODE = os.getenv("CLICKHOUSE_QUERY_NODE")


SHARD_ENDPOINTS = parse_endpoints(os.getenv("CLICKHOUSE_SHARD_PORTS"), [8123, 8125])
ALL_ENDPOINTS = parse_endpoints(os.getenv("CLICKHOUSE_ALL_NODES"), [8123, 8124, 8125, 8126])


def client(endpoint=(HOST, 8123)):
    host, port = endpoint
    return clickhouse_connect.get_client(host=host, port=port, username="default",
                                         password=PASSWORD, send_receive_timeout=7200)


def validate_identifier(value, label):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise SystemExit(f"Invalid {label} {value!r}; use letters, digits and underscores")


def index_type(version, dimensions, quantization):
    """HNSW syntax differs between the old 25.3 and current 25.8 syntax."""
    major, minor = (int(x) for x in version.split(".")[:2])
    if (major, minor) <= (25, 3):
        return f"vector_similarity('hnsw', 'cosineDistance', '{quantization}', 32, 128)"
    return f"vector_similarity('hnsw', 'cosineDistance', {dimensions}, '{quantization}', 32, 128)"


def inspect_dataset(folder, requested_dimension):
    files = sorted(glob.glob(os.path.join(folder, "papers-*.parquet")))
    if not files:
        raise SystemExit(f"No papers-*.parquet files in {folder}")

    dimension = requested_dimension
    manifest_path = Path(folder).parent / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("completed") is False:
            raise SystemExit(f"Embedding manifest is incomplete: {manifest_path}")
        manifest_dim = manifest.get("vector_dimension")
        if manifest_dim:
            if dimension and dimension != manifest_dim:
                raise SystemExit(f"--dimension {dimension} conflicts with manifest dimension {manifest_dim}")
            dimension = int(manifest_dim)

    sample = pq.read_table(files[0], columns=["embedding"]).column("embedding")
    if not len(sample):
        raise SystemExit(f"First Parquet file has no rows: {files[0]}")
    sample_dim = len(sample[0].as_py())
    if dimension and dimension != sample_dim:
        raise SystemExit(f"Requested/manifest dimension {dimension} differs from Parquet vector length {sample_dim}")
    dimension = dimension or sample_dim
    if sample_dim != dimension:
        raise SystemExit(f"Could not determine a consistent embedding dimension ({sample_dim})")

    row_count = sum(pq.ParquetFile(path).metadata.num_rows for path in files)
    print(f"Dataset preflight: {len(files)} Parquet files, {row_count:,} rows, {dimension} dimensions", flush=True)
    return files, dimension, row_count


def recreate(c, database, table, cluster):
    local = f"{database}.{table}_local"
    dist = f"{database}.{table}"
    c.command(f"CREATE DATABASE IF NOT EXISTS {database} ON CLUSTER {cluster}", settings=DDL)
    c.command(f"DROP TABLE IF EXISTS {dist} ON CLUSTER {cluster} SYNC", settings=DDL)
    c.command(f"DROP TABLE IF EXISTS {local} ON CLUSTER {cluster} SYNC", settings=DDL)
    c.command(
        f"""CREATE TABLE {local} ON CLUSTER {cluster}
        (
            id UInt64 DEFAULT cityHash64(arxiv_id),
            arxiv_id String,
            title String,
            abstract String,
            categories Array(String),
            published Date,
            embedding Array(Float32),
            updated_at DateTime DEFAULT now()
        ) ENGINE = ReplicatedMergeTree(
            '/clickhouse/tables/{{shard}}/{database}/{table}_local', '{{replica}}'
        ) ORDER BY id""",
        settings=DDL,
    )
    c.command(
        f"""CREATE TABLE {dist} ON CLUSTER {cluster} AS {local}
        ENGINE = Distributed({cluster}, {database}, {table}_local, cityHash64(id))""",
        settings=DDL,
    )


def create_query_node_table(database, table, cluster):
    """Create the Distributed table on the data-less query node, if configured."""
    if not QUERY_NODE:
        return
    endpoint = parse_endpoints(QUERY_NODE, [])[0]
    c = client(endpoint)
    try:
        c.command(f"CREATE DATABASE IF NOT EXISTS {database}")
        c.command(f"DROP TABLE IF EXISTS {database}.{table} SYNC")
        c.command(
            f"""CREATE TABLE {database}.{table}
            (
                id UInt64 DEFAULT cityHash64(arxiv_id),
                arxiv_id String,
                title String,
                abstract String,
                categories Array(String),
                published Date,
                embedding Array(Float32),
                updated_at DateTime DEFAULT now()
            ) ENGINE = Distributed({cluster}, {database}, {table}_local, cityHash64(id))"""
        )
        print(f"Distributed table created on query node {endpoint[0]}:{endpoint[1]}", flush=True)
    finally:
        c.close()


def insert(c, files, folder, database, table, dimensions):
    total = 0
    for path in files:
        table_data = pq.read_table(path, columns=COLUMNS)
        vectors = table_data.column("embedding")
        if len(vectors):
            lengths = pc.list_value_length(vectors)
            mismatches = pc.indices_nonzero(pc.not_equal(lengths, dimensions))
            if len(mismatches):
                row = mismatches[0].as_py()
                raise SystemExit(f"{path}: row {row} has a vector dimension other than {dimensions}")
        published = pc.cast(pc.strptime(table_data.column("published"), format="%Y-%m-%d", unit="s"),
                            "date32")
        table_data = table_data.set_column(COLUMNS.index("published"), "published", published)
        c.insert_arrow(f"{database}.{table}", table_data,
                       settings={"distributed_foreground_insert": 1})
        total += table_data.num_rows
        print(f"  {os.path.basename(path)}: {total:,} rows", flush=True)
    return total


def parallel_on(endpoints, operation):
    def run(endpoint):
        c = client(endpoint)
        try:
            operation(c)
        finally:
            c.close()

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(endpoints)) as pool:
        list(pool.map(run, endpoints))
    return time.perf_counter() - start


def report(endpoints, database, table):
    for endpoint in endpoints:
        c = client(endpoint)
        try:
            rows, parts = c.query(
                f"SELECT sum(rows), count() FROM system.parts WHERE database = {{db:String}} "
                f"AND table = {{table:String}} AND active",
                parameters={"db": database, "table": f"{table}_local"},
            ).result_rows[0]
            index = c.query(
                "SELECT sum(data_compressed_bytes) FROM system.data_skipping_indices "
                "WHERE database = {db:String} AND table = {table:String} AND name = 'vec_idx'",
                parameters={"db": database, "table": f"{table}_local"},
            ).result_rows[0][0] or 0
        finally:
            c.close()
        print(f"  {endpoint[0]}:{endpoint[1]}: {int(rows or 0):,} rows in {parts} part(s), "
              f"HNSW index {index / 2**20:.0f} MiB")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", help="directory containing papers-*.parquet")
    parser.add_argument("--recreate", action="store_true",
                        help="drop and recreate only the selected database tables; deletes their data")
    parser.add_argument("--quantization", default="bf16", choices=["f32", "f16", "bf16", "i8"])
    parser.add_argument("--dimension", type=int, default=0,
                        help="embedding dimensions; inferred from manifest or Parquet when omitted")
    parser.add_argument("--database", default=DATABASE, help="isolated target database (default: arxiv)")
    parser.add_argument("--table", default=TABLE, help="target table name (default: papers)")
    parser.add_argument("--cluster", default=CLUSTER, help="ClickHouse ON CLUSTER name")
    args = parser.parse_args()

    for label, value in (("database", args.database), ("table", args.table), ("cluster", args.cluster)):
        validate_identifier(value, label)
    files, dimensions, expected_rows = inspect_dataset(args.folder, args.dimension)

    coordinator = client()
    try:
        version = coordinator.query("SELECT version()").result_rows[0][0]
        print(f"ClickHouse {version}; coordinator {HOST}:8123; target {args.database}.{args.table}", flush=True)
        if args.recreate:
            print("Recreating isolated target tables ...", flush=True)
            recreate(coordinator, args.database, args.table, args.cluster)
            create_query_node_table(args.database, args.table, args.cluster)
        elif not coordinator.query(
            f"EXISTS TABLE {args.database}.{args.table}"
        ).result_rows[0][0]:
            raise SystemExit(f"Target {args.database}.{args.table} does not exist; use --recreate to create it")

        print("Inserting ...", flush=True)
        start = time.perf_counter()
        total = insert(coordinator, files, args.folder, args.database, args.table, dimensions)
        print(f"Inserted {total:,} rows in {time.perf_counter() - start:.0f}s", flush=True)
        if total != expected_rows:
            raise RuntimeError(f"Inserted row count {total:,} differs from preflight count {expected_rows:,}")
    finally:
        coordinator.close()

    local_table = f"{args.database}.{args.table}_local"
    parallel_on(ALL_ENDPOINTS, lambda c: c.command(f"SYSTEM SYNC REPLICA {local_table}"))

    print("Merging each shard into one part ...", flush=True)
    secs = parallel_on(SHARD_ENDPOINTS, lambda c: c.command(
        f"OPTIMIZE TABLE {local_table} FINAL", settings={"alter_sync": 2}))
    print(f"Merged in {secs:.0f}s", flush=True)

    coordinator = client()
    try:
        index = index_type(version, dimensions, args.quantization)
        print(f"Building {args.quantization} {dimensions}-dimensional HNSW index on every replica ...", flush=True)
        coordinator.command(
            f"ALTER TABLE {local_table} ON CLUSTER {args.cluster} DROP INDEX IF EXISTS vec_idx",
            settings=DDL,
        )
        coordinator.command(
            f"ALTER TABLE {local_table} ON CLUSTER {args.cluster} ADD INDEX vec_idx embedding "
            f"TYPE {index} GRANULARITY 100000000",
            settings=DDL,
        )
    finally:
        coordinator.close()

    secs = parallel_on(SHARD_ENDPOINTS, lambda c: c.command(
        f"ALTER TABLE {local_table} MATERIALIZE INDEX vec_idx",
        settings={**DDL, "mutations_sync": 2}))
    print(f"Index built in {secs:.0f}s", flush=True)
    report(ALL_ENDPOINTS, args.database, args.table)


if __name__ == "__main__":
    main()
