"""Load the embedded Parquet files into 1-, 2- and 3-shard benchmark tables.

For each shard count N:
  1. create bench.papers_local_Ns on the first N nodes and the Distributed
     table bench.papers_Ns (cluster bench_Nshard, sharded by cityHash64(arxiv_id))
  2. insert every paper with its embedding in one statement
  3. merge each shard into a single part (OPTIMIZE FINAL)
  4. build the HNSW index on all shards in parallel

Timings and sizes go to results/load.csv.

Usage (from the repository root, benchmark cluster running):
    python bench/load_bench.py                      # 1, 2 and 3 shards, bf16 index
    python bench/load_bench.py --shards 3
    python bench/load_bench.py --reindex i8         # rebuild indexes only, other quantization
"""

import argparse
import csv
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

PARQUET_GLOB = "embedded/papers-*.parquet"


def create_tables(shards):
    for node in common.nodes_for(shards):
        c = common.client(node)
        c.command(f"CREATE DATABASE IF NOT EXISTS {common.DB}")
        c.command(f"DROP TABLE IF EXISTS {common.local_table(shards)} SYNC")
        c.command(f"""
            CREATE TABLE {common.local_table(shards)}
            (
                arxiv_id String,
                title String,
                abstract String,
                categories Array(String),
                published Date,
                embedding Array(Float32)
            )
            ENGINE = MergeTree
            ORDER BY arxiv_id
        """)
        c.close()
    c = common.client()
    c.command(f"DROP TABLE IF EXISTS {common.dist_table(shards)} SYNC")
    c.command(f"""
        CREATE TABLE {common.dist_table(shards)} AS {common.local_table(shards)}
        ENGINE = Distributed(bench_{shards}shard, {common.DB}, papers_local_{shards}s, cityHash64(arxiv_id))
    """)
    c.close()


def insert(shards):
    c = common.client(send_receive_timeout=3600)
    start = time.perf_counter()
    c.command(
        f"""
        INSERT INTO {common.dist_table(shards)}
        SELECT arxiv_id, title, abstract, categories, toDate(published), embedding
        FROM file('{PARQUET_GLOB}', Parquet)
        """,
        settings={"distributed_foreground_insert": 1, "max_insert_threads": 4},
    )
    c.close()
    return time.perf_counter() - start


def on_shards(shards, statement, settings=None):
    """Run one statement on every shard in parallel; return the wall time."""
    def run(node):
        c = common.client(node, send_receive_timeout=7200)
        c.command(statement, settings=settings or {})
        c.close()

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=shards) as pool:
        list(pool.map(run, common.nodes_for(shards)))
    return time.perf_counter() - start


def build_index(shards, quantization):
    table = common.local_table(shards)
    ddl = {"allow_experimental_vector_similarity_index": 1}
    on_shards(shards, f"ALTER TABLE {table} DROP INDEX IF EXISTS {common.INDEX}", ddl)
    on_shards(shards, f"ALTER TABLE {table} ADD INDEX {common.INDEX} embedding "
                      f"TYPE {common.index_type(quantization, common.server_version())} "
                      f"GRANULARITY 100000000", ddl)
    return on_shards(shards, f"ALTER TABLE {table} MATERIALIZE INDEX {common.INDEX}",
                     {**ddl, "mutations_sync": 2})


def sizes(shards):
    per_node = {}
    for node in common.nodes_for(shards):
        c = common.client(node)
        rows, data_bytes, parts = c.query(
            "SELECT sum(rows), sum(data_compressed_bytes), count() FROM system.parts "
            "WHERE database = {db:String} AND table = {t:String} AND active",
            parameters={"db": common.DB, "t": f"papers_local_{shards}s"},
        ).result_rows[0]
        index_bytes = c.query(
            "SELECT sum(data_compressed_bytes) FROM system.data_skipping_indices "
            "WHERE database = {db:String} AND table = {t:String} AND name = {i:String}",
            parameters={"db": common.DB, "t": f"papers_local_{shards}s", "i": common.INDEX},
        ).result_rows[0][0]
        per_node[node] = (int(rows), int(data_bytes), int(parts), int(index_bytes or 0))
        c.close()
    return per_node


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--shards", default="1,2,3")
    parser.add_argument("--quantization", default="bf16", choices=common.QUANTIZATIONS)
    parser.add_argument("--reindex", choices=common.QUANTIZATIONS,
                        help="only rebuild the HNSW index with this quantization")
    parser.add_argument("--out", default="bench/results/load.csv")
    args = parser.parse_args()

    shard_counts = [int(s) for s in args.shards.split(",")]
    quantization = args.reindex or args.quantization
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    new_file = not os.path.exists(args.out)
    with open(args.out, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(["timestamp", "shards", "quantization", "rows", "rows_per_shard",
                             "insert_s", "merge_s", "index_build_s",
                             "data_mib", "index_mib", "parts"])
        for shards in shard_counts:
            insert_s = merge_s = ""
            if not args.reindex:
                print(f"[{shards} shard(s)] creating tables and inserting ...", flush=True)
                create_tables(shards)
                insert_s = round(insert(shards), 1)
                print(f"  insert {insert_s}s, merging ...", flush=True)
                merge_s = round(on_shards(shards, f"OPTIMIZE TABLE {common.local_table(shards)} FINAL"), 1)
                print(f"  merge {merge_s}s, building {quantization} index ...", flush=True)
            else:
                print(f"[{shards} shard(s)] rebuilding index as {quantization} ...", flush=True)
            build_s = round(build_index(shards, quantization), 1)
            per_node = sizes(shards)
            rows = sum(v[0] for v in per_node.values())
            row = [datetime.now().isoformat(timespec="seconds"), shards, quantization, rows,
                   "/".join(str(v[0]) for v in per_node.values()), insert_s, merge_s, build_s,
                   round(sum(v[1] for v in per_node.values()) / 2**20, 1),
                   round(sum(v[3] for v in per_node.values()) / 2**20, 1),
                   sum(v[2] for v in per_node.values())]
            writer.writerow(row)
            f.flush()
            print(f"  index {build_s}s | {rows:,} rows ({row[4]}) | "
                  f"data {row[8]} MiB, index {row[9]} MiB", flush=True)


if __name__ == "__main__":
    main()
