"""Load the pre-embedded arXiv Parquet files into the replicated cluster.

Steps:
  1. (--recreate) drop arxiv.papers / arxiv.papers_local on every node and
     create them again from sql/init.sql
  2. insert every Parquet file through the Distributed table
     (rows are routed to a shard by cityHash64(id); each shard's
     ReplicatedMergeTree copies them to the second replica)
  3. merge each shard into one part
  4. add and build the HNSW vector index (sql/vector_index.sql) on every replica

The HNSW index is built last because ClickHouse rejects rows with an
empty embedding once the index exists, and building it once over the
merged data is much faster than indexing every inserted part.

Usage (from the repository root, cluster running: bash cluster.sh up):
    python scripts/load_embedded.py D:/arxiv/arxiv_embedded --recreate
    python scripts/load_embedded.py <folder> --quantization i8
"""

import argparse
import glob
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import clickhouse_connect
import pyarrow.compute as pc
import pyarrow.parquet as pq

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLUSTER = "comp6321_cluster"
HOST = os.getenv("CLICKHOUSE_HOST", "127.0.0.1")
PASSWORD = os.getenv("CLICKHOUSE_PASSWORD", "clickhouse")
# One node per shard (clickhouse-1 / clickhouse-3); mutations started there
# are replicated to the other replica of the shard.
SHARD_PORTS = [8123, 8125]
ALL_PORTS = {"clickhouse-1": 8123, "clickhouse-2": 8124, "clickhouse-3": 8125, "clickhouse-4": 8126}
COLUMNS = ["arxiv_id", "title", "abstract", "categories", "published", "embedding"]
DIMENSIONS = 384  # all-MiniLM-L6-v2
DDL = {"distributed_ddl_task_timeout": 600, "allow_experimental_vector_similarity_index": 1}


def client(port=8123):
    return clickhouse_connect.get_client(host=HOST, port=port, username="default",
                                         password=PASSWORD, send_receive_timeout=7200)


def index_type(c, quantization):
    """HNSW index definition for the server's version.

    25.3 takes (type, distance, quantization, M, ef_construction); 25.8 needs
    the dimension as well: (type, distance, dimensions, quantization, M, ef_construction).
    """
    major, minor = (int(x) for x in c.query("SELECT version()").result_rows[0][0].split(".")[:2])
    if (major, minor) <= (25, 3):
        return f"vector_similarity('hnsw', 'cosineDistance', '{quantization}', 32, 128)"
    return f"vector_similarity('hnsw', 'cosineDistance', {DIMENSIONS}, '{quantization}', 32, 128)"


def sql_statements(path):
    text = re.sub(r"--[^\n]*", "", open(path, encoding="utf-8").read())
    return [s.strip() for s in text.split(";") if s.strip()]


def recreate(c):
    c.command(f"DROP TABLE IF EXISTS arxiv.papers ON CLUSTER {CLUSTER} SYNC", settings=DDL)
    c.command(f"DROP TABLE IF EXISTS arxiv.papers_local ON CLUSTER {CLUSTER} SYNC", settings=DDL)
    for statement in sql_statements(os.path.join(ROOT, "sql", "init.sql")):
        c.command(statement, settings=DDL)


def insert(c, folder):
    files = sorted(glob.glob(os.path.join(folder, "papers-*.parquet")))
    if not files:
        raise SystemExit(f"No papers-*.parquet files in {folder}")
    total = 0
    for path in files:
        table = pq.read_table(path, columns=COLUMNS)
        published = pc.cast(pc.strptime(table.column("published"), format="%Y-%m-%d", unit="s"),
                            "date32")
        table = table.set_column(COLUMNS.index("published"), "published", published)
        c.insert_arrow("arxiv.papers", table,
                       settings={"distributed_foreground_insert": 1})
        total += table.num_rows
        print(f"  {os.path.basename(path)}: {total:,} rows", flush=True)
    return total


def on_shards(statement, settings):
    def run(port):
        c = client(port)
        c.command(statement, settings=settings)
        c.close()

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(SHARD_PORTS)) as pool:
        list(pool.map(run, SHARD_PORTS))
    return time.perf_counter() - start


def report():
    for name, port in ALL_PORTS.items():
        c = client(port)
        rows, parts = c.query("SELECT sum(rows), count() FROM system.parts WHERE database = 'arxiv' "
                              "AND table = 'papers_local' AND active").result_rows[0]
        index = c.query("SELECT sum(data_compressed_bytes) FROM system.data_skipping_indices "
                        "WHERE database = 'arxiv' AND table = 'papers_local' AND name = 'vec_idx'"
                        ).result_rows[0][0] or 0
        c.close()
        print(f"  {name}: {int(rows):,} rows in {parts} part(s), HNSW index {index / 2**20:.0f} MiB")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", help="folder with papers-*.parquet (embeddings/README.md)")
    parser.add_argument("--recreate", action="store_true",
                        help="drop and recreate the tables first (deletes their data)")
    parser.add_argument("--quantization", default="bf16", choices=["f32", "f16", "bf16", "i8"])
    args = parser.parse_args()

    c = client()
    if args.recreate:
        print("Recreating tables from sql/init.sql ...", flush=True)
        recreate(c)

    print("Inserting ...", flush=True)
    start = time.perf_counter()
    total = insert(c, args.folder)
    print(f"Inserted {total:,} rows in {time.perf_counter() - start:.0f}s", flush=True)

    for port in SHARD_PORTS + [8124, 8126]:
        sc = client(port)
        sc.command("SYSTEM SYNC REPLICA arxiv.papers_local")
        sc.close()

    print("Merging each shard into one part ...", flush=True)
    secs = on_shards("OPTIMIZE TABLE arxiv.papers_local FINAL", {"alter_sync": 2})
    print(f"Merged in {secs:.0f}s", flush=True)

    print(f"Building the {args.quantization} HNSW index on every replica ...", flush=True)
    c.command(f"ALTER TABLE arxiv.papers_local ON CLUSTER {CLUSTER} DROP INDEX IF EXISTS vec_idx",
              settings=DDL)
    c.command(f"ALTER TABLE arxiv.papers_local ON CLUSTER {CLUSTER} ADD INDEX vec_idx embedding "
              f"TYPE {index_type(c, args.quantization)} "
              f"GRANULARITY 100000000", settings=DDL)
    secs = on_shards("ALTER TABLE arxiv.papers_local MATERIALIZE INDEX vec_idx",
                     {**DDL, "mutations_sync": 2})
    print(f"Index built in {secs:.0f}s", flush=True)
    c.close()
    report()


if __name__ == "__main__":
    main()
