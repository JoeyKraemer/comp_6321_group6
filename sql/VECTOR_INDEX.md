# HNSW Vector Index

## Overview

`sql/vector_index.sql` adds an HNSW `vector_similarity` index on
`arxiv.papers_local`, on every shard and replica.

- Index: `vec_idx` on `embedding`
- Algorithm: HNSW, distance `cosineDistance`
- Quantization: `bf16` (also tested: `f32`, `f16`, `i8`)
- HNSW parameters: 32 connections per layer, candidate list 128 at build time
- `GRANULARITY 100000000`: one HNSW graph per data part

Queries go to the `arxiv.papers` Distributed table. Each shard searches its
own HNSW graph, and the coordinator merges the per-shard top-k results.

## Apply

The index requires every row to have its embedding first:

    bash cluster.sh up
    bash cluster.sh load
    python scripts/generate_embeddings.py
    docker compose exec -T clickhouse-1 clickhouse-client \
        --user default --password clickhouse --multiquery < sql/vector_index.sql

Check that it exists on all four replicas:

    SELECT hostName(), name, type_full,
           formatReadableSize(data_compressed_bytes) AS size
    FROM clusterAllReplicas('comp6321_cluster', system.data_skipping_indices)
    WHERE table = 'papers_local';

## Querying with the index

Three conditions, all verified on our ClickHouse 25.3 cluster:

1. **Query shape:** `ORDER BY cosineDistance(embedding, <vector>) LIMIT k`
   (an `AS dist` alias is fine).
2. **No `WHERE` clause.** Any filter, including `notEmpty(embedding)` or a
   category filter, makes 25.3 fall back to an exact scan. Filtered vector
   search needs a newer ClickHouse.
3. **`SETTINGS prefer_localhost_replica = 0`.** Without it, the coordinator's
   own shard is read through a local shortcut that skips the index, while
   remote shards still use it.

Example:

    WITH <query vector> AS q
    SELECT title, cosineDistance(embedding, q) AS dist
    FROM arxiv.papers
    ORDER BY dist ASC
    LIMIT 10
    SETTINGS prefer_localhost_replica = 0;

Useful settings:

- `query_plan_try_use_vector_search = 0` turns the index off (exact baseline).
  `use_skip_indexes = 0` is not a reliable way to do this.
- `hnsw_candidate_list_size_for_search` sets ef_search (default 256).
- `force_data_skipping_indices = 'vec_idx'` makes a query fail if the index
  is not used. Handy for checking a query shape.

## Benchmark

`scripts/vector_index_benchmark.py` compares exact search with HNSW through the
Distributed table: recall@k, median server time, rows read and index size.

    python scripts/vector_index_benchmark.py
    python scripts/vector_index_benchmark.py --ef 16,64,256 --queries 50
    python scripts/vector_index_benchmark.py --quantizations f32,f16,bf16,i8 --csv results.csv

`--quantizations` rebuilds the index on every shard per variant and leaves the
last one in place. Put `bf16` last to restore the default.

## Results on the 1000-paper sample

Four-node cluster (2 shards x 2 replicas), 30 queries, k = 10.

| Quantization | Index size, all 4 replicas | vs f32 | recall@10 |
|---|---|---|---|
| f32 | 3101 KiB | - | 1.000 |
| f16 | 1594 KiB | -49% | 1.000 |
| bf16 | 1594 KiB | -49% | 1.000 |
| i8 | 841 KiB | -73% | 1.000 |

Latency was 25-50 ms for both exact and HNSW, with no consistent difference.
Every query read all 1000 rows.

## Why the sample shows no speedup

In ClickHouse 25.3 the vector index selects **granules** (8192 rows by
default), then distances are computed exactly for every row in them. With
about 500 rows per shard, each shard is one granule, so there is nothing to
skip and HNSW returns the exact answer.

A separate single-node test copied the same 1000 papers into a table with
`index_granularity = 32`. There, HNSW read a median of **288 of 1000 rows**
with recall@10 = 1.000, against 1000 rows for the exact scan. That confirms
the index works; its speedup appears once each shard holds many granules.

## Limitations and notes for the team

- **Full dataset required for the scaling story.** The ANN vs exact speedup
  and any recall loss only show with many granules per shard (the full
  dataset, millions of rows).
- **Ingestion order.** Once the index exists, inserts with empty embeddings
  are rejected. For the full dataset, insert rows with their embeddings in the
  same statement, or add the index after the embedding step.
- **Syntax version.** The 3-argument form
  `vector_similarity('hnsw', 'cosineDistance', 384)` from the proposal is not
  accepted by 25.3. Use the 2-argument or 5-argument form shown above.
- **Hybrid queries.** Category or date filters run as exact scans on 25.3.
  This still works well at our scale; ClickHouse 25.8+ adds filtered vector
  search if the cluster is upgraded.
- The feature is experimental in 25.3: creating the index needs
  `SET allow_experimental_vector_similarity_index = 1`.

## Full dataset (1M papers): 25.3 has no index cache

Measured on the bench cluster (`bench/`), 1,000,000 papers, 384 dims, bf16:

| | 1 shard | 2 shards | 3 shards |
|---|---|---|---|
| exact scan, warm p50 | ~790 ms | ~800 ms | ~790 ms |
| HNSW ef=256, warm p50, **25.3** | 2,706 ms | 1,574 ms | 1,288 ms |
| HNSW ef=256, warm p50, **25.8** | 23 ms | 30 ms | 30 ms |

- **ClickHouse 25.3 reloads the whole HNSW graph from disk on every query.**
  It has no vector-index cache (and the skipping-index cache does not hold
  it), so at 1M rows HNSW is *slower* than the exact scan on 25.3. Sharding
  helps only because each node loads a smaller graph.
- **25.5+ caches the graph** (`vector_similarity_index_cache_size`, see
  `bench/clickhouse/config.xml`). On 25.8 the first query loads it (1-2 s),
  later queries take 20-40 ms at recall@10 >= 0.996.
- **Syntax changed in 25.8**: 3 or 6 arguments,
  `vector_similarity('hnsw', 'cosineDistance', 384, 'bf16', 32, 128)`.
  `bench/common.py:index_type()` picks the form from `SELECT version()`.
  Index files built by 25.3 still work on 25.8 once the table metadata uses
  the new syntax; downgrading 25.8 -> 25.3 on the same volume does not work.
- **Main cluster upgraded to 25.8** (branch `langgraph-agent`, 2026-12-04).
- **The query must order by the plain distance expression**:
  `ORDER BY cosineDistance(embedding, q)`. Ordering by a rounded alias
  (`round(cosineDistance(...), 3) AS dist ... ORDER BY dist`) silently runs an
  exact scan.
- **Filters on 25.8**: the default (`vector_search_filter_strategy = 'auto'`)
  usually post-filters the index's top k, which can return fewer than k rows
  for selective filters (3 of 10 for `q-bio` since 2026-06). Use
  `vector_search_filter_strategy = 'prefilter'` for complete results (exact
  scan of the matching rows, ~0.5-1 s at 1M rows).
