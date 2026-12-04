# Benchmarks (Part B)

Exact search vs the HNSW index on 1, 2 and 3 shards, over 1,000,000 embedded
arXiv papers: latency (warm and cold), recall@10, throughput, index build time
and quantization (f32 / f16 / bf16 / i8).

This uses its **own three-node cluster** (`docker-compose.bench.yml`, project
`comp6321-bench`, HTTP ports 18123-18125), separate from the main 2x2 cluster,
so the same machine can host 1-, 2- and 3-shard tables side by side.

## Files

| File | Purpose |
|---|---|
| `docker-compose.bench.yml` | Three single-replica nodes, 4 CPUs / 7 GB each |
| `clickhouse/config.xml` | The `bench_1shard` / `bench_2shard` / `bench_3shard` clusters and the index cache |
| `load_bench.py` | Creates the tables, inserts the Parquet files, merges, builds the HNSW index |
| `run_benchmarks.py` | Latency, recall and throughput; writes `results/*.csv` |
| `plot_results.py` | Turns the CSVs into `results/plots/*.png` |
| `common.py` | Connection, settings and index-syntax helpers |

## Run

Stop the main cluster first (it needs the memory): `bash cluster.sh down`.

```bash
pip install -r bench/requirements.txt
export BENCH_DATA_DIR=D:/arxiv/arxiv_embedded     # papers-*.parquet + queries.parquet
docker compose -p comp6321-bench -f bench/docker-compose.bench.yml up -d

python bench/load_bench.py                         # 1, 2, 3 shards, bf16 (~45 min)
python bench/run_benchmarks.py --data $BENCH_DATA_DIR --label bf16      # ~35 min

# Quantization variants (3 shards only; each rebuild takes 5-8 min)
python bench/load_bench.py --shards 3 --reindex i8
python bench/run_benchmarks.py --data $BENCH_DATA_DIR --shards 3 --label i8 --skip-cold --skip-throughput
# ... same for f32 and f16, then --reindex bf16 to restore

python bench/plot_results.py
```

Environment variables: `BENCH_IMAGE` (default `clickhouse/clickhouse-server:25.8`),
`BENCH_CPUS` (4), `BENCH_MEMORY` (7g; a single node must hold the whole 1M
graph), `CLICKHOUSE_PASSWORD` (clickhouse).

## Method

- Queries: 100 held-out papers from `queries.parquet` (not in the corpus), k=10.
- Recall@10: HNSW top 10 vs the exact top 10 of the same table.
- Warm: each query runs once untimed, then 5 times; the median server-side
  time (`elapsed_ns`) is kept. Cold: 20 queries, with ClickHouse caches dropped
  on every node before each one (the OS file cache is not dropped).
- Throughput: 1, 4 and 8 clients for 20 s each; client-side latency.
- `ef` = `hnsw_candidate_list_size_for_search` (16, 64, 256).
- Exact runs set `query_plan_try_use_vector_search = 0`.

## Results and caveats

See `results/` and `../sql/VECTOR_INDEX.md`. In short (25.8, warm):
HNSW 23-30 ms at recall 0.996-0.997 vs ~790 ms exact; i8 shrinks the index to
30% of f32 but recall drops to 0.927.

- All three nodes share one laptop, so the exact scan does not get faster
  with more shards: one node scans 333k rows in ~260 ms alone but ~620 ms when
  all three scan at once (shared cores and memory bandwidth, no disk reads).
- `latency.csv` rows labelled `bf16-25.3` are a shorter run (20 queries,
  2 repeats) on ClickHouse 25.3, which has no index cache.
- The bench tables shard by `cityHash64(arxiv_id)`; the main cluster by
  `cityHash64(id)` with `id = cityHash64(arxiv_id)`. Both spread rows evenly.
