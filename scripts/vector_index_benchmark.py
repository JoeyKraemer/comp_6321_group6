"""Exact vs HNSW search on the distributed arXiv table: recall@k and latency.

Query vectors are embeddings of papers already in the table, chosen with a
fixed hash so every run uses the same queries. For each query the script runs

  exact : full scan, vector index switched off (query_plan_try_use_vector_search = 0)
  hnsw  : the same SQL with the vector index on

through the Distributed table and compares the top-k ids (recall@k) and the
server-side query time.

Usage (from the repository root, cluster running, sql/vector_index.sql applied):
    python scripts/vector_index_benchmark.py
    python scripts/vector_index_benchmark.py --k 10 --queries 50 --ef 8,32,256
    python scripts/vector_index_benchmark.py --quantizations f32,bf16,f16,i8
    python scripts/vector_index_benchmark.py --csv results.csv

--quantizations rebuilds vec_idx on every shard once per variant (it changes
the cluster schema) and leaves the last variant in place. On the full 1M
dataset each rebuild takes about 13 minutes; use bench/ for 1M-row numbers.
"""

import argparse
import csv
import os
import statistics
import time

import clickhouse_connect

TABLE = "arxiv.papers"
LOCAL_TABLE = "arxiv.papers_local"
CLUSTER = "comp6321_cluster"
INDEX = "vec_idx"

# On ClickHouse 25.3 the coordinator's own shard skips the vector index unless
# every shard is queried over the network; see README "Vector index".
BASE_SETTINGS = {"prefer_localhost_replica": 0}

SEARCH_SQL = f"""
    SELECT id, cosineDistance(embedding, {{q:Array(Float32)}}) AS dist
    FROM {TABLE}
    ORDER BY dist ASC
    LIMIT {{k:UInt32}}
"""


def client():
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "127.0.0.1"),
        port=int(os.getenv("CLICKHOUSE_PORT", "8123")),
        username=os.getenv("CLICKHOUSE_USER", "default"),
        password=os.getenv("CLICKHOUSE_PASSWORD", "clickhouse"),
    )


def sample_queries(c, n):
    rows = c.query(
        f"SELECT embedding FROM {TABLE} WHERE notEmpty(embedding) "
        f"ORDER BY cityHash64(id, 'bench') LIMIT {{n:UInt32}}",
        parameters={"n": n},
    ).result_rows
    return [r[0] for r in rows]


def run(c, vector, k, settings):
    result = c.query(SEARCH_SQL, parameters={"q": vector, "k": k}, settings=settings)
    elapsed_ms = int(result.summary.get("elapsed_ns", 0)) / 1e6
    rows_read = int(result.summary.get("read_rows", 0))
    return [row[0] for row in result.result_rows], elapsed_ms, rows_read


def index_check(c, vector, k):
    """Fail loudly if the HNSW path does not actually use the index."""
    try:
        c.query(
            SEARCH_SQL,
            parameters={"q": vector, "k": k},
            settings={**BASE_SETTINGS, "force_data_skipping_indices": INDEX},
        )
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(
            f"Vector index '{INDEX}' is not used by the search query. "
            f"Apply sql/vector_index.sql first.\n{exc}"
        )


def index_size(c):
    row = c.query(
        "SELECT sum(data_compressed_bytes), count() "
        f"FROM clusterAllReplicas('{CLUSTER}', system.data_skipping_indices) "
        f"WHERE database = 'arxiv' AND table = 'papers_local' AND name = '{INDEX}'"
    ).result_rows[0]
    return int(row[0]), int(row[1])


def index_type(c, quantization):
    """25.3: (type, distance, quantization, M, ef); 25.8 also needs the dimension."""
    major, minor = (int(x) for x in c.query("SELECT version()").result_rows[0][0].split(".")[:2])
    if (major, minor) <= (25, 3):
        return f"vector_similarity('hnsw', 'cosineDistance', '{quantization}', 32, 128)"
    return f"vector_similarity('hnsw', 'cosineDistance', 384, '{quantization}', 32, 128)"


def rebuild_index(c, quantization):
    ddl_settings = {"allow_experimental_vector_similarity_index": 1}
    c.command(
        f"ALTER TABLE {LOCAL_TABLE} ON CLUSTER {CLUSTER} DROP INDEX IF EXISTS {INDEX}",
        settings=ddl_settings,
    )
    c.command(
        f"ALTER TABLE {LOCAL_TABLE} ON CLUSTER {CLUSTER} ADD INDEX {INDEX} embedding "
        f"TYPE {index_type(c, quantization)} "
        "GRANULARITY 100000000",
        settings=ddl_settings,
    )
    c.command(
        f"ALTER TABLE {LOCAL_TABLE} ON CLUSTER {CLUSTER} MATERIALIZE INDEX {INDEX}",
        settings={**ddl_settings, "mutations_sync": 2},
    )


def benchmark(c, queries, k, repeats, ef_values, label):
    exact_settings = {**BASE_SETTINGS, "query_plan_try_use_vector_search": 0}
    results = []

    exact_ids, exact_times, exact_rows = [], [], []
    for vector in queries:
        run(c, vector, k, exact_settings)  # warm-up
        times = []
        for _ in range(repeats):
            ids, ms, rows_read = run(c, vector, k, exact_settings)
            times.append(ms)
        exact_ids.append(set(ids))
        exact_times.append(statistics.median(times))
        exact_rows.append(rows_read)
    results.append(
        {"variant": label, "method": "exact", "ef_search": "",
         "recall": 1.0, "median_ms": statistics.median(exact_times),
         "median_rows_read": statistics.median(exact_rows)}
    )

    for ef in ef_values:
        ann_settings = {**BASE_SETTINGS, "hnsw_candidate_list_size_for_search": ef}
        recalls, ann_times, ann_rows = [], [], []
        for vector, truth in zip(queries, exact_ids):
            run(c, vector, k, ann_settings)  # warm-up
            times = []
            for _ in range(repeats):
                ids, ms, rows_read = run(c, vector, k, ann_settings)
                times.append(ms)
            recalls.append(len(truth & set(ids)) / k)
            ann_times.append(statistics.median(times))
            ann_rows.append(rows_read)
        results.append(
            {"variant": label, "method": "hnsw", "ef_search": ef,
             "recall": statistics.mean(recalls), "median_ms": statistics.median(ann_times),
             "median_rows_read": statistics.median(ann_rows)}
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--queries", type=int, default=50)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--ef", default="16,64,256",
                        help="comma-separated hnsw_candidate_list_size_for_search values")
    parser.add_argument("--quantizations", default="",
                        help="comma-separated: rebuild the index per value (f32,f16,bf16,i8)")
    parser.add_argument("--csv", default="", help="write results to this CSV file")
    args = parser.parse_args()

    c = client()
    total = c.query(f"SELECT count() FROM {TABLE}").result_rows[0][0]
    queries = sample_queries(c, args.queries)
    ef_values = [int(x) for x in args.ef.split(",") if x.strip()]
    variants = [x.strip() for x in args.quantizations.split(",") if x.strip()] or [None]

    print(f"{total} rows, {len(queries)} queries, k={args.k}, {args.repeats} timed runs each\n")
    all_results = []
    for quantization in variants:
        if quantization:
            print(f"Rebuilding {INDEX} with {quantization} quantization ...")
            start = time.perf_counter()
            rebuild_index(c, quantization)
            print(f"  done in {time.perf_counter() - start:.1f}s")
        label = quantization or "current index"
        index_check(c, queries[0], args.k)
        size, replicas = index_size(c)
        rows = benchmark(c, queries, args.k, args.repeats, ef_values, label)
        for r in rows:
            r["index_kib_all_replicas"] = round(size / 1024, 1)
            r["replicas"] = replicas
        all_results.extend(rows)

    header = (f"{'variant':14s} {'method':6s} {'ef_search':>9s} {'recall@'+str(args.k):>10s} "
              f"{'median ms':>10s} {'rows read':>10s} {'index KiB':>10s}")
    print(header)
    print("-" * len(header))
    for r in all_results:
        print(f"{r['variant']:14s} {r['method']:6s} {str(r['ef_search']):>9s} "
              f"{r['recall']:>10.3f} {r['median_ms']:>10.2f} {r['median_rows_read']:>10.0f} "
              f"{r['index_kib_all_replicas']:>10.1f}")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(all_results[0].keys()))
            writer.writeheader()
            writer.writerows(all_results)
        print(f"\nWrote {args.csv}")


if __name__ == "__main__":
    main()
