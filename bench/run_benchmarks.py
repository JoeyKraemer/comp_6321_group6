"""Exact vs HNSW search on 1-, 2- and 3-shard tables: latency, recall, throughput.

Query vectors are the held-out papers in queries.parquet (not in the corpus).

Latency (one query at a time, server-side time from ClickHouse):
  warm  every query runs once to warm up, then --repeats times; median kept
  cold  ClickHouse caches dropped on every node before each run
        (marks, uncompressed data, the vector-index cache holding the HNSW
        graphs on 25.5+, primary index, page/mmap caches; the OS file cache
        is not dropped)

Recall@k of HNSW is measured against the exact top-k of the same table.

Throughput: --concurrency clients send queries back to back for --duration
seconds; queries per second and client-side p50/p95 latency.

Results go to bench/results/ (latency.csv, latency_raw.csv, throughput.csv).

Usage (from the repository root, after bench/load_bench.py):
    python bench/run_benchmarks.py --data D:/arxiv/arxiv_embedded
    python bench/run_benchmarks.py --data ... --shards 3 --ef 16,64,256 --queries 200
    python bench/run_benchmarks.py --data ... --label i8 --skip-throughput
"""

import argparse
import csv
import os
import statistics
import sys
import threading
import time
from datetime import datetime

import pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

SEARCH_SQL = """
    SELECT arxiv_id, cosineDistance(embedding, {{q:Array(Float32)}}) AS dist
    FROM {table}
    ORDER BY dist ASC
    LIMIT {{k:UInt32}}
"""


def load_queries(folder, n):
    table = pq.read_table(os.path.join(folder, "queries.parquet"), columns=["embedding"])
    return [list(v) for v in table.column("embedding").to_pylist()[:n]]


def run(c, table, vector, k, settings):
    result = c.query(SEARCH_SQL.format(table=table), parameters={"q": vector, "k": k},
                     settings=settings)
    summary = result.summary or {}
    return ([r[0] for r in result.result_rows],
            int(summary.get("elapsed_ns", 0)) / 1e6,
            int(summary.get("read_rows", 0)))


def check_index_used(c, table, vector, k):
    try:
        c.query(SEARCH_SQL.format(table=table), parameters={"q": vector, "k": k},
                settings={**common.QUERY_SETTINGS, "force_data_skipping_indices": common.INDEX})
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"HNSW index not used on {table}; run bench/load_bench.py first.\n{exc}")


def pct(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def latency_runs(c, table, queries, k, repeats, settings, cold):
    """Return per-query (ids, median_ms, rows_read)."""
    out = []
    for vector in queries:
        if cold:
            common.drop_caches()
            ids, ms, rows = run(c, table, vector, k, settings)
        else:
            run(c, table, vector, k, settings)  # warm-up
            samples = [run(c, table, vector, k, settings) for _ in range(repeats)]
            ids, rows = samples[0][0], samples[0][2]
            ms = statistics.median(s[1] for s in samples)
        out.append((ids, ms, rows))
    return out


def throughput(table, queries, k, settings, clients, duration):
    stop = time.perf_counter() + duration
    latencies, lock = [], threading.Lock()

    def worker(offset):
        c = common.client()
        i = offset
        local = []
        while time.perf_counter() < stop:
            t = time.perf_counter()
            c.query(SEARCH_SQL.format(table=table),
                    parameters={"q": queries[i % len(queries)], "k": k}, settings=settings)
            local.append((time.perf_counter() - t) * 1000)
            i += clients
        c.close()
        with lock:
            latencies.extend(local)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(clients)]
    start = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - start
    return len(latencies) / elapsed, pct(latencies, 50), pct(latencies, 95), len(latencies)


def writer_for(path, header):
    new = not os.path.exists(path)
    f = open(path, "a", newline="", encoding="utf-8")
    w = csv.writer(f)
    if new:
        w.writerow(header)
    return f, w


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", required=True, help="folder with queries.parquet")
    parser.add_argument("--shards", default="1,2,3")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--ef", default="16,64,256",
                        help="hnsw_candidate_list_size_for_search values")
    parser.add_argument("--cold-queries", type=int, default=20)
    parser.add_argument("--concurrency", default="1,4,8")
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--label", default="bf16", help="tag for this run, e.g. the quantization")
    parser.add_argument("--skip-cold", action="store_true")
    parser.add_argument("--skip-throughput", action="store_true")
    parser.add_argument("--out", default="bench/results")
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    queries = load_queries(args.data, args.queries)
    ef_values = [int(x) for x in args.ef.split(",") if x.strip()]
    stamp = datetime.now().isoformat(timespec="seconds")

    lat_f, lat_w = writer_for(os.path.join(args.out, "latency.csv"),
                              ["timestamp", "label", "shards", "method", "ef_search", "cache", "k",
                               "queries", f"recall_at_k", "p50_ms", "p95_ms", "mean_ms",
                               "median_rows_read"])
    raw_f, raw_w = writer_for(os.path.join(args.out, "latency_raw.csv"),
                              ["timestamp", "label", "shards", "method", "ef_search", "cache",
                               "query", "ms", "rows_read", "recall"])
    thr_f, thr_w = writer_for(os.path.join(args.out, "throughput.csv"),
                              ["timestamp", "label", "shards", "method", "ef_search", "clients",
                               "duration_s", "queries_done", "qps", "p50_ms", "p95_ms"])

    c = common.client()
    for shards in [int(s) for s in args.shards.split(",")]:
        table = common.dist_table(shards)
        total = c.query(f"SELECT count() FROM {table}").result_rows[0][0]
        check_index_used(c, table, queries[0], args.k)
        print(f"\n=== {shards} shard(s): {total:,} papers, {len(queries)} queries, k={args.k} ===",
              flush=True)

        caches = ["warm"] + ([] if args.skip_cold else ["cold"])
        for cache in caches:
            qs = queries if cache == "warm" else queries[: args.cold_queries]
            exact = latency_runs(c, table, qs, args.k, args.repeats, common.EXACT_SETTINGS,
                                 cold=(cache == "cold"))
            truth = [set(ids) for ids, _, _ in exact]
            variants = [("exact", "", common.EXACT_SETTINGS, exact)]
            for ef in (ef_values if cache == "warm" else [max(ef_values)]):
                settings = {**common.QUERY_SETTINGS, "hnsw_candidate_list_size_for_search": ef}
                variants.append(("hnsw", ef, settings,
                                 latency_runs(c, table, qs, args.k, args.repeats, settings,
                                              cold=(cache == "cold"))))
            for method, ef, _, results in variants:
                recalls = [len(t & set(ids)) / args.k for t, (ids, _, _) in zip(truth, results)]
                times = [ms for _, ms, _ in results]
                rows = [r for _, _, r in results]
                for i, ((_, ms, r), rec) in enumerate(zip(results, recalls)):
                    raw_w.writerow([stamp, args.label, shards, method, ef, cache, i,
                                    round(ms, 3), r, rec])
                lat_w.writerow([stamp, args.label, shards, method, ef, cache, args.k, len(qs),
                                round(statistics.mean(recalls), 4), round(pct(times, 50), 2),
                                round(pct(times, 95), 2), round(statistics.mean(times), 2),
                                int(statistics.median(rows))])
                print(f"  {cache:4s} {method:5s} ef={str(ef):>4s}  recall@{args.k}="
                      f"{statistics.mean(recalls):.3f}  p50={pct(times, 50):8.2f} ms  "
                      f"p95={pct(times, 95):8.2f} ms  rows read={int(statistics.median(rows)):,}",
                      flush=True)
            lat_f.flush()
            raw_f.flush()

        if not args.skip_throughput:
            ef = max(ef_values)
            for method, settings in (("exact", common.EXACT_SETTINGS),
                                     ("hnsw", {**common.QUERY_SETTINGS,
                                               "hnsw_candidate_list_size_for_search": ef})):
                for clients in [int(x) for x in args.concurrency.split(",")]:
                    qps, p50, p95, n = throughput(table, queries, args.k, settings, clients,
                                                  args.duration)
                    thr_w.writerow([stamp, args.label, shards, method,
                                    ef if method == "hnsw" else "", clients, args.duration, n,
                                    round(qps, 2), round(p50, 2), round(p95, 2)])
                    thr_f.flush()
                    print(f"  load {method:5s} clients={clients:2d}  {qps:8.1f} q/s  "
                          f"p50={p50:8.2f} ms  p95={p95:8.2f} ms", flush=True)
    c.close()
    for f in (lat_f, raw_f, thr_f):
        f.close()
    print(f"\nResults in {args.out}/")


if __name__ == "__main__":
    main()
