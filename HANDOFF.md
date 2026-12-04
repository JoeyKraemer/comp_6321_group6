# Handoff: status of parts A, B and C

Written 2026-12-04. Parts A (cluster), B (benchmarks) and C (LangGraph agent)
are done and tested on 1,000,000 embedded arXiv papers. Part D (fault-tolerance
experiments, report, slides) is not started.

Step-by-step instructions (Windows commands included) are in `RUNNING.md`.

## Where the work is

| Branch | Contents |
|---|---|
| `langgraph-agent` | Part C agent (`langgraph/`), schema fixes (`sql/init.sql`, `sql/load_arxiv.sql`), the 1M loader (`scripts/load_embedded.py`), this file |
| `benchmarks` | Part B: `bench/` (separate 1/2/3-shard cluster, scripts, results, plots), `embeddings/` (Kaggle notebook), `sql/VECTOR_INDEX.md` |
| `main` | Part A cluster: `docker-compose.yml`, `cluster.sh`, `scripts/test_failover.sh` (the `langgraph-agent` branch upgrades it to ClickHouse 25.8) |
| `embedding-generation` | Naomi's in-cluster embedding script for the small JSON sample (`scripts/generate_embeddings.py`) |

**Merge all three into `main`.** The READMEs cross-reference each other's
files (`bench/`, `embeddings/`, `sql/vector_index.sql`,
`scripts/generate_embeddings.py`). The branches add different files, so they
merge without conflicts.

## Data

- 1,000,000 most recent arXiv papers (published 2023-06-02 .. 2026-11-25),
  embedded with `all-MiniLM-L6-v2` (384 dims, normalized) on a Kaggle T4 in
  50 min. Also 1,000 held-out query papers (seed 6231) for recall tests.
- Files: `papers-000..019.parquet`, `queries.parquet`, `manifest.json` (1.9 GB).
- **Download:** public Kaggle dataset
  <https://www.kaggle.com/datasets/bluedragonz/arxiv-1m-minilm-embeddings>,
  or re-run `embeddings/kaggle_embed_arxiv.ipynb` (see `embeddings/README.md`).

## Reproduce

```bash
# A: main cluster (2 shards x 2 replicas + Keeper), ClickHouse 25.8
./cluster.sh up
pip install -r scripts/requirements-load.txt
python scripts/load_embedded.py <data-folder> --recreate   # ~15 min: insert, merge, HNSW index
./cluster.sh warm          # load the index into memory on every replica (after any restart)
# C: agent (Ollama with qwen3.5:9b, or an Anthropic key; see langgraph/README.md)
cd langgraph && python chat.py "recent papers on speculative decoding"
python make_demo_sql.py   # writes demo_sql/*.sql to paste into the Play UI (localhost:8123/play)
# B: benchmarks (separate 3-node cluster; see bench/ on the benchmarks branch)
# full steps in bench/README.md
BENCH_DATA_DIR=<data-folder> docker compose -p comp6321-bench -f bench/docker-compose.bench.yml up -d
python bench/load_bench.py
python bench/run_benchmarks.py --data <data-folder> --label bf16
python bench/plot_results.py
```

Main cluster after the load (25.8): shard 01 = 499,849 papers, shard 02 =
500,151, both replicas identical, bf16 HNSW index 428 MiB per replica
(insert 136 s, merge 31 s, index build 754 s). Warm searches through the
Distributed table: 40-200 ms with the index, ~750 ms exact; filtered
(category/date) searches 0.5-1 s.

## Results (Part B)

1M papers, 100 held-out queries, k=10, ClickHouse 25.8, warm cache:

| | 1 shard | 2 shards | 3 shards |
|---|---|---|---|
| exact scan p50 | 791 ms | 797 ms | 786 ms |
| HNSW ef=256 p50 / recall@10 | 23 ms / 0.996 | 30 ms / 0.997 | 30 ms / 0.997 |
| HNSW cold p50 (graph load) | 2,199 ms | 1,212 ms | 976 ms |
| throughput, 8 clients (exact / HNSW) | 0.9 / 61 q/s | 1.2 / 51 q/s | 1.4 / 42 q/s |

Quantization (3 shards, ef=256): f32 1,590 MiB recall 1.000; f16 and bf16
855 MiB recall 1.000 / 0.997; i8 487 MiB recall 0.927.

Plots: `bench/results/plots/` (latency, speedup, recall vs latency, warm vs
cold, throughput, load time, quantization, 25.3 vs 25.8).

**How to read them:**
- **HNSW is ~30x faster than the exact scan** at the same recall (0.996+).
- **Sharding does not speed up queries here**, because all "nodes" are
  containers on one laptop. A single node scans its 333k rows in ~260 ms, but
  ~620 ms when all three scan at once: they share the same cores and memory
  bandwidth (0 disk reads; everything is in page cache). On separate machines
  the exact scan should scale with shards. Say this in the report.
- **Sharding does help cold HNSW** (each node loads a smaller graph) and
  **index build time** (1,214 s on 1 shard vs 604 s on 3).

## Gotchas

- **The cluster was upgraded from 25.3 to 25.8** (2026-12-04): 25.3 has no
  vector-index cache, so every HNSW query reloaded the graph (1.3-2.7 s,
  slower than the exact scan). 25.8 caches it (`vector_similarity_index_cache_size`
  in `clickhouse/config.xml`). The first query after a restart loads it (~2 s).
  The proposal's 3-argument index syntax is the 25.8 one.
- **Index syntax differs by version**: 25.3 `vector_similarity('hnsw','cosineDistance','bf16',32,128)`,
  25.8 `vector_similarity('hnsw','cosineDistance',384,'bf16',32,128)`.
  `scripts/load_embedded.py` picks the right one. 25.8 cannot open tables
  created with the 25.3 syntax: drop them before upgrading, then reload.
- **The index only matches `ORDER BY cosineDistance(embedding, <literal>)`**,
  unrounded. `ORDER BY round(...)` silently falls back to an exact scan.
- **Filtered searches** (category, date): by default 25.8 asks the index for
  the nearest rows and filters afterwards, which returns fewer than k papers
  when the filter is selective (3 of 10 in a test). The agent and demo file 3
  set `vector_search_filter_strategy = 'prefilter'` (filter, then exact scan).
- Do not reference `embedding` in a `WHERE` of an index query on 25.8 (e.g.
  `notEmpty(embedding)`): it fails with "Not found column embedding".
- Queries through the Distributed table need `prefer_localhost_replica = 0`
  for the index to be used on every shard (re-checked on 25.8: without it the
  coordinator's own shard scans ~530k rows). Add it to any query typed by hand
  in the Play UI.
- **After any restart** (including `./cluster.sh test-failover`) the first
  vector search on each replica takes seconds while it loads the graph (16 s
  measured). Run `./cluster.sh warm` before a demo.
- `./cluster.sh load` (the JSON sample) inserts rows without embeddings, so it
  fails once the HNSW index exists. Use it only on an empty cluster.
- Once the index exists, rows with empty embeddings are rejected. Load
  embeddings first, then build the index (the loader does this).
- Run the agent from inside `langgraph/`; from the repo root the folder
  shadows the `langgraph` package. Use `127.0.0.1`, not `localhost`, for Ollama on Windows.
- Memory: the bench cluster needs ~7 GB per node (`BENCH_MEMORY=7g`). With the
  main cluster running, a 9B Ollama model can run out of RAM; close the bench
  cluster first. On CPU an agent answer takes several minutes; a GPU or the
  Anthropic provider is much faster.

## Demo checklist

1. `./cluster.sh up`, then `./cluster.sh warm` (prints 756 MiB per replica).
2. Play UI fallback: paste `langgraph/demo_sql/*.sql` into http://localhost:8123/play
   (file 1 ~40 ms with the index vs file 2 ~750 ms exact, same results).
3. Agent: `cd langgraph && python chat.py`, or LangGraph Studio at
   `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024`
   (needs a free LangSmith login; not tested).
4. LLM: the local `qwen3.5:9b` takes 7-11 min per answer on CPU, too slow
   for a 5-minute slot. Use `LLM_PROVIDER=anthropic` (`claude-haiku-5-5`, needs
   `ANTHROPIC_API_KEY` in `langgraph/.env`; configuration checked, no live call
   made) or a GPU machine.

## Open items

- **Part D:** fault tolerance on the real data. `scripts/test_failover.sh`
  (on `main`) does kill-a-replica on toy tables; point it at `arxiv.papers` and
  show queries still return 1,000,000 rows with one replica per shard down.
- Decide the LLM for the demo (local Ollama is slow on CPU).
- Report sections: methodology (`bench/`), results tables and plots above,
  the single-host limitation, the 25.3 vs 25.8 finding.
