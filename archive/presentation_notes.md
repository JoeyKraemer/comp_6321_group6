# Presentation notes: Distributed Vector Search in ClickHouse

Everything needed to present and demo the project, in one place. Numbers come from the result files named next to each table; nothing here is estimated unless marked **(not measured)**.

Course slot: 5 min presentation + 5 min demo. Team: 5 members.

---

## 1. The story (30 seconds)

Universities and institutes produce reports, theses and articles and want to archive them so they stay findable. Keyword search only works if you already know the right words. We store **embeddings next to metadata in a sharded and replicated ClickHouse cluster**, so semantic search scales by adding nodes and keeps answering when a node dies. A **LangGraph agent** on top answers questions in plain language with cited sources.

arXiv (1.5M papers) is only the demo corpus. Another archive means swapping data and embeddings, not redesigning the system.

Questions the project answers:

1. How do two embedding models compare on 1.5M papers? (MiniLM 384 dims vs Qwen3-Embedding 0.6B, 1024 dims)
2. How does the cluster behave when workers die? (reads, writes, hard power cut)
3. How do exact search and HNSW approximate search compare? (latency, recall, concurrency)
4. Does choosing the shard key to match the query filter let ClickHouse skip shards? (shard pruning, E6: yes, measured)

---

## 2. Course criteria map (25 points)

| Criterion | Pts | Where we cover it |
|---|---:|---|
| Dataset > 500 MB | 1 | arXiv metadata snapshot 5.7 GB (Kaggle `Cornell-University/arxiv`); embedded Parquet sets in `.embeddings/` |
| Files > 3 | 0.5 | Many Parquet shards per model (`papers-*.parquet`) |
| Data preparation / ingestion | 0.5 | Embedding pipeline (`embeddings/`), `scripts/load_embedded.py` (id hashing, category arrays, merge, index build) |
| Interesting story | 2 | Section 1 |
| Demo of >= 3 distributed features | 7 | Section 5 (5 features) |
| Virtualization / containers / cloud / VM (2 of) | 3 | Docker Compose + 5 libvirt VMs (Fedora Server 45) |
| >= 3 features, one per member | 4 | Section 5 assignment table |
| Clarity and time | 2 | Section 9 run of show |
| Application or examples | 2 | LangGraph RAG agent, `langgraph/demo_sql/` |
| Paper (>= 3 pages VLDB LaTeX, layout, clarity) | 3 | **Not in the repo yet.** Section 10 |

---

## 3. System setup

### Topology (5 VMs on one physical host)

Architecture diagram: [`architecture.svg`](architecture.svg) (repo root). Show it on the architecture slide; the ASCII sketch below is the text version.

![Architecture](architecture.svg)

```
                       Fedora host (framework laptop, Ryzen AI HX 370, Radeon 890M, 96 GB RAM)
                       Ollama (GPU) + LangGraph containers, host networking, :2024
                                         |
                                         v
        ch-keeper 192.168.122.150  (2 vCPU)  <-- ONLY entry point
        ClickHouse Keeper (Raft, single node) + data-less ClickHouse coordinator
              |                 |                 |                 |
   ch-worker1 .19         ch-worker2 .130   ch-worker3 .220    ch-worker4 .184
   shard 01 replica 1     shard 01 replica 2 shard 02 replica 1 shard 02 replica 2
   (4 vCPU, 8 GiB each, container limits WORKER_CPUS=4.0, WORKER_MEMORY=8G)
```

- **Cluster name:** `comp6321_cluster`. 2 shards x 2 replicas, `internal_replication=true`.
- **ClickHouse version:** 25.8.33.6 (25.3 has no vector-index cache; HNSW queries were slower than exact scans there).
- **Entry point:** LangGraph and loaders connect through the coordinator on the keeper VM. Stopping any worker leaves the entry point alive.
- **Networking:** VM containers use `network_mode: host`. `ON CLUSTER` DDL does not work behind Docker's bridge network. firewalld must allow TCP 8123, 9000, 9009 (plus 9181 and 9234 on the keeper VM).
- **Compose files:** `docker/vms/ch-worker/`, `docker/vms/ch-keeper/`, host side `docker/compose/`. Per-VM demo env values in `docker/environmentals/*.env`. Start/stop over SSH: `scripts/vm-docker.sh`. Full setup guide: `VM_DOCKER_TEMPLATE.md`.
- **Config:** `docker/config/cluster.xml` (shards, replicas, Keeper, interserver ports, vector index cache 4 GiB), `docker/vms/ch-keeper/keeper.xml`.
- **Earlier single-host dev setup:** root `docker-compose.yml` + `cluster.sh` (4 containers + Keeper on localhost). Not used for the VM demo.

### Data

- **Corpus:** first 1.5M arXiv papers (titles + abstracts) plus 1,000 held-out query papers (not in the corpus).
- **Two embedding models, each in its own database:**

| Database | Model | Dims | Rows | Per replica on disk | HNSW index per replica | Index build |
|---|---|---:|---:|---|---|---|
| `arxiv_minilm` | `locusai/all-minilm-l6-v2` (Ollama) | 384 | 1,500,000 | 2.14 GiB | about 642 MiB | 901 s |
| `arxiv_qwen3` | `qwen3-embedding:0.6b` (Ollama) | 1024 | 1,500,000 | 4.84 GiB | about 1.53 GiB | 1118 s |

- **Per-shard rows:** 750,443 (shard 1) and 749,557 (shard 2) in both databases. Replicas identical, no replication delay, queues empty (`results/run1/e1_inventory/inventory.json`).
- **Index:** HNSW, `vector_similarity('hnsw','cosineDistance',<dims>,'bf16',32,128)`.
- **Schema** (`sql/init.sql`): `ReplicatedMergeTree` local table `papers_local` (`id`, `arxiv_id`, `title`, `abstract`, `categories Array(String)`, `published`, `embedding Array(Float32)`, `updated_at`), Distributed table `papers` sharded by `cityHash64(id)`.
- **Loader:** `scripts/load_embedded.py <parquet-folder> --database arxiv_minilm --dimension 384 --recreate`. Inserts through the coordinator, merges, builds the index. Original load logs (index build times 901 s and 1118 s): `experiments/results/load/load_minilm.log`, `load_qwen.log`. Index build was not rerun in `run1`.
- **Embedding generation:** `embeddings/kaggle_embed_arxiv.ipynb` (Kaggle GPU) and `embeddings/ollama_ab_experiment.py` (1.5M MiniLM / Qwen3 sets via Ollama). Verification: `embeddings/verify_embeddings.py`.
- **Kaggle 1M dataset (earlier work):** <https://www.kaggle.com/datasets/bluedragonz/arxiv-1m-minilm-embeddings>.

### The agent (application)

`langgraph/`: `graph.py` (agent node + tool node), `tools.py`, `retrieval.py`, `llm.py`, `settings.py`, `chat.py`.

| Tool | What it runs |
|---|---|
| `search_papers` | top-k by `cosineDistance` to the query embedding |
| `search_papers_in_categories` | same with a category `WHERE` (hybrid vector + SQL) |
| `research_areas_for_topic` | nearest 50 papers, `ARRAY JOIN` categories, `GROUP BY` |

- Chat model local via Ollama (`qwen3.5:9b` tested; about 40 s per question on the Radeon 890M, query embedding + search about 0.1 s). Hosted option: `LLM_PROVIDER=anthropic`.
- Filtered searches set `vector_search_filter_strategy = 'prefilter'`. Without it 25.8 searches the index first, filters afterwards and can return fewer than k rows.
- Known issue: one test answer showed a citation-numbering mismatch. The planned evaluation should score it.
- Demo SQL for the ClickHouse Play UI (`http://<coordinator>:8123/play`): `langgraph/demo_sql/1..6_*.sql` and `all_demo_queries.sql` (semantic, exact, hybrid filter, group by, similar to a paper, cluster layout). Generated by `langgraph/make_demo_sql.py`.

---

## 4. Gotchas to remember on stage

- **Warm the indexes first.** After any restart the first vector search on each replica loads its HNSW graph (seconds, 16 s measured once). `./cluster.sh warm` locally; on the VMs run a few searches per model.
- The index only matches `ORDER BY cosineDistance(embedding, <literal>)`. `ORDER BY round(...)` silently falls back to an exact scan.
- Queries through Distributed need `prefer_localhost_replica = 0` for the index to be used on every shard (the experiment helpers set it).
- Do not reference `embedding` in a `WHERE` of an index query on 25.8.
- Once the index exists, rows with empty embeddings are rejected. Load embeddings first, then index.
- Run the agent from inside `langgraph/` (the folder name shadows the package from the repo root).
- All VMs share one physical host. **Sharding cannot show real compute speedups here**, and Keeper is one VM, so this demonstrates **worker-node failover only**, not host or Keeper failure.

---

## 5. Distributed features (one per member)

| # | Feature | Owner | Status | What to show (about 1 min) |
|---|---|---|---|---|
| 1 | **Sharding** | member 1 | built | Rows split 750,443 / 749,557 by `cityHash64(id)`; a distributed vector query touches both shards. `SELECT shardNum(), count() FROM arxiv_minilm.papers GROUP BY 1` |
| 2 | **Replication** | member 2 | built | Two replicas per shard hold identical data (`system.replicas`: `absolute_delay=0`, `queue_size=0`); a write on one replica appears on the partner |
| 3 | **Failover** | member 3 | built, measured | Kill a worker VM, same queries keep returning identical results (Section 7, E4) |
| 4 | **Coordination (Keeper)** | member 4 | built, weak | Keeper (Raft) runs `ON CLUSTER` DDL and the replication log. **Single node = single point of failure**; a 3-node ensemble with a leader kill is the proposed upgrade (not built) |
| 5 | **Shard pruning** | member 5 | built and measured | Section 8: a category query contacts 1 shard instead of 2 and reads 44% fewer rows |

Honest framing for the questions part: virtualization and containers are deployment tooling, not distributed features. The 5 VMs matter because they make failover real.

Consistency/availability trade-off (quorum inserts, `select_sequential_consistency`, `skip_unavailable_shards`) was discussed as an alternative fifth feature **(not built, not measured)**.

---

## 6. Experiment results (run `run1`)

All raw files under `experiments/results/run1/`. Recorded 2026-12-10, git commit `0ab677a`, ClickHouse 25.8.33.6. Figures: `results/run1/plots/` (`e1_storage_and_build.png`, `e2_recall_latency.png`, `e3_concurrency.png`, `e4_failover_timelines.png`, `e4_recovery_times.png`, `e5_model_agreement.png`); use them on slides. Scripts in `experiments/`; the same steps by hand in `experiments/MANUAL_STEPS.md`. (`experiments/` is currently untracked in git: commit it.)

| Experiment | Script | Output |
|---|---|---|
| E1 inventory | `e1_inventory.py` | `e1_inventory/inventory.json` |
| E2 exact vs HNSW, per model | `e2_retrieval.py` | `e2_retrieval/retrieval.csv`, `top10.json`, `run.json` |
| E3 concurrency | `e3_concurrency.py` | `e3_concurrency/concurrency.csv` |
| E4 failover | `e4_failover.py` | `e4_failover/*.json`, `logs/e4_part*.log` |
| E5 100 evaluation questions | `e5_questions.py`, `score_labels.py` | labelling sheet to `eval/` (**labels not filled in; not scored**) |
| E6 shard pruning | `build_papers_by_cat.py`, `e6_pruning.py` | `e6_pruning_prefilter/`, `e6_pruning_postfilter/` (+ `_ccache_on` variants), `logs/build_papers_by_cat.log` |
| Plots / summary | `make_plots.py`, `summarize.py --stamp run1` | `results/run1/plots/` (6 PNG), `results/run1/SUMMARY.md` (generated) |

### E2: exact scan vs HNSW (200 held-out queries, k=10, through the coordinator)

| Model | Method | p50 ms | p95 ms | Recall@10 | Rows read |
|---|---|---:|---:|---:|---:|
| MiniLM | exact | 210.0 | 263.9 | 1.000 | 1,494,944 |
| MiniLM | HNSW ef=16 | 11.8 | 14.0 | 0.954 | 77,320 |
| MiniLM | HNSW ef=64 | 12.0 | 14.0 | 0.993 | 77,405 |
| MiniLM | HNSW ef=128 | 12.2 | 14.3 | 0.998 | 77,385 |
| MiniLM | HNSW ef=256 | 13.8 | 21.2 | 0.999 | 77,385 |
| MiniLM | HNSW ef=512 | 14.6 | 17.2 | 1.000 | 77,385 |
| Qwen3 | exact | 557.2 | 757.4 | 1.000 | 1,500,000 |
| Qwen3 | HNSW ef=16 | 16.4 | 19.8 | 0.961 | 39,816 |
| Qwen3 | HNSW ef=64 | 18.8 | 48.5 | 0.995 | 39,826 |
| Qwen3 | HNSW ef=128 | 18.1 | 50.7 | 0.999 | 39,826 |
| Qwen3 | HNSW ef=256 | 20.6 | 52.2 | 1.000 | 39,826 |
| Qwen3 | HNSW ef=512 | 21.4 | 46.0 | 1.000 | 39,826 |

Takeaways:
- HNSW is about **15x faster (MiniLM) and about 27x faster (Qwen3)** than the exact scan at recall >= 0.99.
- Recall here is HNSW vs exact **on the same vectors**: it measures index approximation, not whether results are semantically relevant. Relevance (nDCG, human labels) is E5 and is not done.
- Qwen3 exact scan is slower because vectors are 1024 vs 384 dims.

### E3: concurrency (HNSW ef=256, 20 s per level, 0 errors everywhere)

| Clients | MiniLM qps | MiniLM p50 / p95 ms | Qwen3 qps | Qwen3 p50 / p95 ms |
|---:|---:|---|---:|---|
| 1 | 70.0 | 13.8 / 17.5 | 47.6 | 19.8 / 29.0 |
| 2 | 90.2 | 18.0 / 54.2 | 65.5 | 22.8 / 78.7 |
| 4 | 98.8 | 27.4 / 86.6 | 83.4 | 39.1 / 86.3 |
| 8 | 115.0 | 77.4 / 103.6 | 81.7 | 96.0 / 164.1 |
| 16 | 103.0 | 149.4 / 239.5 | 72.7 | 207.5 / 318.8 |
| 32 | 108.3 | 287.0 / 479.0 | 79.2 | 384.3 / 651.6 |

Throughput saturates at about 4-8 clients (about 115 qps MiniLM, about 83 qps Qwen3); beyond that latency grows, throughput does not. Expected: 4 vCPUs per worker on shared host cores.

### E4: failover (background client queries both models through the coordinator the whole time)

Timeline per scenario: 15 s steady load, kill, hold 40 s after unreachable, restart, 15 s after sync. "Overlap" = fraction of the top-10 identical to the all-up baseline.

| Scenario | Queries | Errors | Min overlap | p50 / p95 / max ms | Unreachable after | Back and in sync after restart |
|---|---:|---:|---:|---|---|---|
| baseline (all up) | 1,545 | 0 | 1.0 | 17.2 / 43.8 / 94 | none | none |
| graceful shutdown, worker1 | 4,781 | 0 | 1.0 | 16.5 / 25.1 / 87 | 0.7 s | 14.0 s |
| **hard power cut** (`virsh destroy`), worker3 | 4,965 | 0 | 1.0 | 16.0 / 22.5 / **1,979** | 2.5 s | 14.1 s |
| **one replica of each shard** down (worker2 + worker4, hard) | 4,800 | 0 | 1.0 | 16.3 / 28.8 / **2,396** | 4.5 s | 15.4 s |
| **write path**, worker4 hard-killed during inserts | 4,413 | 0 | 1.0 | 16.6 / 49.3 / 182 | 2.3 s | 14.0 s |
| **whole shard down** (worker1 + worker2, hard) | 1,506 | **1,033** | 1.0 (answered queries only) | 16.6 / 36.3 / 2,041 | 4.5 s | 14.7 s |

Details:
- **Zero failed queries and identical results whenever at least one replica of every shard stays up** (single worker, one replica per shard, writes during an outage).
- **Latency outliers (about 2 s) are not proven to be failover cost.** In the power-cut run the two 2 s queries happened at 11 and 13 s, *before* the kill at 15 s; the whole-shard run had three such queries before its kill as well. They are most likely cold HNSW loads on a replica the warm-up did not touch. Only the one-replica-per-shard run has a 2.4 s query right after the kill (at 15.3 s), a single sample. Do not present "2 s failover detection" as a result; p50 stays about 16 ms throughout.
- **Write path:** 83 batches of 500 rows, 41,500 rows attempted, **41,500 accepted, 0 failed**, while worker4 was down. After restart the replicas caught up: worker1 20,754 and worker2 20,754 (shard 1), worker3 20,746 and worker4 20,746 (shard 2), total 41,500 through the coordinator.
- **Whole shard down** (worker1 + worker2 killed together): 1,033 of 1,506 queries failed, as expected, because no replica of that shard is left. The first query after the kill hung until the 30 s client timeout; later ones failed in about 3 ms. With `skip_unavailable_shards=1` all 40 probe queries succeeded but kept only about 41 % of the true top 10 (the surviving shard's part). After restart the cluster answered again about 14.7 s later. (The first attempt at the write-path scenario failed on a table definition and was rerun; logs `logs/e4_part1.log` and `e4_part2.log`.) The outage lasted about 3.5 min instead of 40 s because the partial-result probe waited on timeouts.
- The Compose-only automated test (`./cluster.sh test-failover`, `scripts/test_failover.sh`) covers one-replica outage, whole-shard outage (query fails while the other shard is queryable) and recovery on toy tables.

### Earlier benchmark (Part B, different setup; do not mix with run1)

`bench/` on a separate 3-node single-replica laptop cluster, 1M papers, MiniLM, 100 queries: HNSW about 30x faster than exact at recall 0.996+ (exact about 790 ms vs 23-30 ms). Sharding **did not speed up the exact scan** (791 / 797 / 786 ms on 1 / 2 / 3 shards) because all nodes shared one machine's cores and memory bandwidth; it did help cold HNSW load (2,199 -> 976 ms) and index build time (1,214 s -> 604 s). Quantization (3 shards, ef=256): f32 1,590 MiB recall 1.000; f16 / bf16 855 MiB recall 1.000 / 0.997; i8 487 MiB recall 0.927. Plots in `bench/results/plots/`, method in `bench/README.md`, summary in `HANDOFF.md`. Per-1M numbers differ from run1 (1.5M, VMs, 25.8, different hardware).

---

## 7. Open items and honest limits

- **E5** (100 evaluation questions, `eval/questions.md`, 40 dev / 60 test, single reviewer): relevance labels are not filled in, so **MiniLM vs Qwen3 quality is not decided**. Only speed, size and index cost are compared so far.
- **Mode B** (model-written read-only SQL vs the fixed tools) is not built. Chat-model comparison (Gemma 4, Qwen 3.8, Qwen 3.5) not run.
- **Recall figures are HNSW-vs-exact**, not human relevance.
- Failover tested: graceful, hard power cut, write path, one replica per shard, whole shard down. **Not tested/claimed:** Keeper failure, host failure, network partitions, failover through the LangGraph agent.
- **Hardware during `run1`:** workers had 4 vCPUs and 8 GiB (the plan said 2 vCPU / 4 GiB). Rerun under a new run name if the report must match the plan.
- **E2 queries are embeddings of held-out papers**, not natural-language questions, and the model latency gap is confounded with vector size (384 vs 1024 dims).
- **Timing definitions:** "unreachable after" is the HTTP port closing (0.7-4.5 s, coarse). "In sync" is `system.replicas` showing no delay or queue; it was already true at boot because the outages were short, so it is not a measured catch-up time (the write-path row counts are the real evidence).
- Everything shares one physical host; Keeper is a single VM.
- One earlier agent run showed a citation-numbering mismatch.
- Project docs describe "failover recovered in about 15 s": run1 gives 14.0-15.4 s after restart.

---

## 8. Feature 5: shard pruning (built and measured)

**Idea:** `arxiv_minilm.papers` is sharded by `cityHash64(id)`, so a category filter can never skip a shard. A second copy sharded by **primary category** (`categories[1]`) lets ClickHouse send `WHERE primary_category = 'cs.LG'` to one shard only (`optimize_skip_unused_shards = 1`).

**It sits next to the normal setup:** same cluster and Keeper, new tables only (`arxiv_minilm.papers_by_cat_local` / `papers_by_cat`), existing tables and indexes untouched, MiniLM only, all 1.5M rows, same HNSW parameters (bf16, 32, 128).

### Files

- `sql/shard_by_category.sql`: schema and the statements for reference.
- `experiments/build_papers_by_cat.py`: creates the tables, copies 1.5M rows in 16 chunks (30 s), checks the row count and that **no category is stored on more than one shard**, then builds the HNSW index (399 s). `--recreate` redoes it.
- `experiments/e6_pruning.py`: category-filtered vector search on three variants, 8 categories x 30 held-out queries each (240 queries per variant):
  - `by_id`: existing `papers` table, filter `categories[1] = X` (cannot prune)
  - `by_cat_all`: new table, pruning off (asks both shards)
  - `by_cat_prune`: new table, `optimize_skip_unused_shards=1` + `force_optimize_skip_unused_shards=1` (errors if pruning did not happen, so success proves it)
  Records latency, rows read, replicas contacted (from `system.query_log` on the workers), Recall@10 against an exact scan within the category. Options: `--strategy prefilter|postfilter`, `--condition-cache`.
- Outputs: `results/run1/e6_pruning_prefilter/`, `e6_pruning_postfilter/`, and the same with `_ccache_on` (`pruning.csv`, `categories.json`, `run.json`); logs in `results/run1/logs/`.

### The new table

| | Rows | Categories |
|---|---:|---:|
| shard 1 | 926,861 (62%) | 152 |
| shard 2 | 573,139 (38%) | 151 |

(by-id table: 750,443 / 749,557.) **The category key is skewed**: shard 1 holds 62% of the rows. Tested categories: hep-ph (shard 2, 64,579 papers), quant-ph, hep-th, cs.CV, cond-mat.mes-hall (shard 2), cs.LG, cond-mat.mtrl-sci, gr-qc.

### Result (prefilter, condition cache off, 240 queries per variant, 1.5M papers)

`vector_search_filter_strategy = 'prefilter'` is what the agent uses: filter first, then scan the matching rows. Every variant returned 10 of 10 rows with Recall@10 = 1.000.

| Variant | p50 ms | p95 ms | Rows read | Replicas contacted |
|---|---:|---:|---:|---:|
| `by_id` (existing table) | 404.4 | 520.8 | 1,499,413 | 2 |
| `by_cat_all` (pruning off) | 208.3 | 280.6 | 1,500,000 | 2 |
| `by_cat_prune` (pruning on, forced) | 201.7 | 269.0 | 838,430 | **1** |

By the shard that owns the category (p50 ms, rows read):

| Owner shard | `by_cat_all` | `by_cat_prune` |
|---|---|---|
| shard 1 (62%, 180 queries) | 220 ms, 1,500,000 | 214 ms, 926,861 |
| shard 2 (38%, 60 queries) | 151 ms, 1,500,000 | 152 ms, 573,139 |

**What this shows**

- **Pruning works.** The forced run never errored, and the query log shows 1 replica contacted instead of 2, also for the vector search query shape.
- **Work drops, latency barely does.** Rows read fall 44% (1.5M to 838k on average, exactly the owning shard's size). p50 improves only 3% (208 to 202 ms), because the two shards run in parallel and the query waits for the slower one: a query on the owning shard costs about the same whether or not the other shard is also asked. The saving is **total cluster work** (CPU, I/O, the other shard stays free for other queries), so the benefit should show under concurrent load. **That was not measured.**
- **Skew shows in latency.** A shard-2 category answers in about 152 ms, a shard-1 category in about 214 ms, because shard 1 holds more rows.
- **Do not claim `by_id` -> `by_cat` is a 2x speedup from sharding.** `by_id` filters on `categories[1]` (reads the whole array column) while `by_cat` filters on a plain String column, so that 404 vs 208 ms gap mixes the column change with the sharding change. The clean comparison is `by_cat_all` vs `by_cat_prune`.
- **Costs:** skewed shards (62/38), queries without a category filter still hit every shard, and papers are stored under their first category only.

### Plots (`experiments/results/run1/plots/`)

Regenerate with `python make_plots.py --stamp run1 --only e6` (needs matplotlib; `--only e6` leaves the E1-E5 figures alone).

| File | Shows | Use it for |
|---|---|---|
| `e6_pruning_overview.png` | Rows read, shards contacted, p50 / p95 for the three variants | The main pruning slide |
| `e6_latency_by_owner_shard.png` | p50 by which shard owns the category, pruning off vs on | Why latency barely changes (the owning shard sets the pace) and the skew effect |
| `e6_shard_skew.png` | Rows per shard, hash of id (50/50) vs hash of category (62/38) | The cost of the category key |
| `e6_filter_strategy.png` | Rows returned and Recall@10, postfilter vs prefilter | The "default silently returns too few papers" finding |
| `e6_condition_cache.png` | Rows read and p50 with the query condition cache off vs on | The benchmarking pitfall |

### Findings worth mentioning

1. **Filtered HNSW silently returns too few rows by default.** With `vector_search_filter_strategy = 'postfilter'` (the 25.8 default) the index finds the nearest neighbours first and filters afterwards. For these category filters it returned only 0.6 to 1.4 of 10 rows, Recall@10 0.06 to 0.12, at about 20 ms (the fast numbers only mean it returned almost nothing). Pruning still worked there (1 replica contacted, half the rows read), but the results are useless. That is why the agent sets `prefilter`.
2. **ClickHouse's query condition cache hides the cost of not pruning.** It is on by default (`use_query_condition_cache = 1`). With it on, `by_cat_all` read only 936k rows instead of 1.5M, because after the first query it remembers the non-owning shard has no matching granules. Benchmarks that repeat a filter should turn it off. Results with it on are kept in `e6_pruning_*_ccache_on/` (p50 `by_cat_all` 211 ms and `by_cat_prune` 204 ms for shard-1 categories).
3. **`INSERT ... SELECT` between Distributed tables does not reshard by default.** This server has `parallel_distributed_insert_select = 2`, so each shard copied its own rows into its own local table and 151 categories ended up on both shards. The build script sets it to 0 and verifies that every category sits on exactly one shard.
4. **A data-less coordinator cannot `CREATE TABLE ... AS <local table>`.** The Distributed table is created with explicit columns, once on the workers (`ON CLUSTER`) and once directly on the coordinator (it is not a cluster member).

### Capacity (checked before building, from ClickHouse system tables)

Each worker had about 34 GiB free disk and 7.74 GiB RAM. The MiniLM copy adds about 2.1 GiB disk and about 0.64 GiB index per worker (shard 1 is larger because of the skew). A Qwen3 copy was ruled out (about 1.5 GiB more index RAM, cache pressure).

### Caveats

- Only 2 shards on one physical host: the best case is skipping 1 shard of 2, and the shards compete for the same cores, so absolute latency gains are small.
- Filtering on `primary_category` misses papers that list the category second, so results differ from `has(categories, X)`.
- 8 categories, 30 queries each, one run; no confidence intervals.
- Keep other tables' indexes out of the cache while benchmarking this one (cache is 4 GiB per node).

### Reproduce

```bash
cd experiments   # needs CLICKHOUSE_PASSWORD and requirements.txt installed
python build_papers_by_cat.py --recreate
python e6_pruning.py --stamp run1 --strategy prefilter
python e6_pruning.py --stamp run1 --strategy postfilter
python e6_pruning.py --stamp run1 --strategy prefilter --condition-cache   # shows the cache effect
```

Manual check of pruning in the Play UI (should contact one shard):

```sql
SELECT arxiv_id FROM arxiv_minilm.papers_by_cat
WHERE primary_category = 'cs.LG'
ORDER BY cosineDistance(embedding, [...384 floats...]) LIMIT 10
SETTINGS optimize_skip_unused_shards = 1, force_optimize_skip_unused_shards = 1,
         vector_search_filter_strategy = 'prefilter', prefer_localhost_replica = 0;
```

---

## 9. Run of show (5 min talk + 5 min demo)

Talk (5 min, about 1 min per member): story and goal -> architecture and data -> HNSW and the E2/E3 numbers -> failover results -> limits and what is next.

Demo (5 min, scripted, rehearsed):

1. (Before the slot) start VMs, run the check in Section 11, warm both indexes.
2. Show cluster layout: `SELECT shard_num, replica_num, host_address FROM system.clusters WHERE cluster='comp6321_cluster'`.
3. Sharding + replication: row split per shard, `system.replicas` delay 0.
4. Agent question through the coordinator: `docker exec comp6321-langgraph python chat.py "your question"` (about 40 s with `qwen3.5:9b`; **pre-run one question and keep the output as fallback**).
5. Failover: run a query loop, shut down one worker VM, show the same answers; restart takes about 14 s to be back in sync. Scripted loop is `experiments/e4_failover.py`; **do not run the full script live** (it takes minutes).
6. Pruning demo: one filtered query with `force_optimize_skip_unused_shards=1` on `papers_by_cat` (works) next to the same query on `papers` (reads both shards). See Section 8.

Fallbacks: ClickHouse Play UI with `langgraph/demo_sql/*.sql`; recorded E4 numbers and the failover timeline figure from Section 6.

---

## 10. Paper (VLDB LaTeX, 3+ pages)

No `.tex` file exists in the repo. Needed sections: Abstract, Introduction, System, Demo Scenario. Suggested mapping: System = Section 3 + 5 (one subsection per feature), Demo Scenario = Sections 8-9, results = E2/E3/E4 tables. Limits (Section 7) belong in the paper too.

---

## 11. Commands cheat sheet

```bash
cd /home/jerry/work/university/concordia/comp_6321_group6
export CLICKHOUSE_PASSWORD=$(grep ^CLICKHOUSE_PASSWORD= docker/environmentals/ch-worker-1.env | cut -d= -f2-)
export CH=192.168.122.150
q() { curl -s --user "default:$CLICKHOUSE_PASSWORD" "http://${2:-$CH}:8123/" --data-binary "$1"; }

# VMs (libvirt system connection)
virsh -c qemu:///system list --all
for d in ch-keeper ch-worker1 ch-worker2 ch-worker3 ch-worker4; do virsh -c qemu:///system start $d; done
virsh -c qemu:///system shutdown ch-worker1        # graceful
virsh -c qemu:///system destroy  ch-worker3        # hard power cut

# Health
q "SELECT shard_num, replica_num, host_address FROM system.clusters WHERE cluster='comp6321_cluster' ORDER BY 1,2"
q "SELECT count() FROM arxiv_minilm.papers"; q "SELECT count() FROM arxiv_qwen3.papers"      # 1500000 each
q "SELECT hostName(), database, is_readonly, absolute_delay, queue_size FROM clusterAllReplicas('comp6321_cluster', system.replicas) WHERE database LIKE 'arxiv%'"

# Stacks over SSH (SSHPASS = VM root password)
sshpass -e scripts/vm-docker.sh start|stop|status <keeper|worker-1..worker-4|all>

# Agent
docker exec comp6321-langgraph python chat.py "your question"

# Experiments (from experiments/, after pip install -r requirements.txt)
python e1_inventory.py --stamp run1
python e2_retrieval.py --stamp run1
python e3_concurrency.py --stamp run1
python e4_failover.py --stamp run1        # destructive: stops and starts worker VMs
python e5_questions.py --stamp run1       # needs Ollama running; writes eval/relevance_pool.csv
python summarize.py --stamp run1 && python make_plots.py --stamp run1
```

Notes:
- SSH to the VMs needs a key or the root password; key auth is not set up on this host. Disk and memory were read through ClickHouse system tables instead.
- VM passwords and the ClickHouse demo password are demo values only; never put real credentials in the repo.

---

## 12. File map

| Path | What |
|---|---|
| `README.md`, `RUNNING.md`, `HANDOFF.md` | overview, step-by-step run guide, status and older 1M results |
| `EXPERIMENT_PLAN.md` | approved experiment plan and decisions (2026-12-08) |
| `VM_DOCKER_TEMPLATE.md`, `docker/` | VM deployment guide, per-VM Compose projects, cluster/keeper XML, demo env files |
| `clickhouse/` | config for the earlier local 4-node stack |
| `sql/` | `init.sql`, `vector_index.sql`, `load_arxiv.sql`, `VECTOR_INDEX.md`, `shard_by_category.sql` |
| `scripts/` | `load_embedded.py`, `vm-docker.sh`, `test_failover.sh`, embedding helpers |
| `embeddings/` | Kaggle notebook, Ollama A/B embedding script, verification |
| `bench/` | earlier 1/2/3-shard benchmark, results and plots |
| `experiments/` | E1-E6 scripts, `MANUAL_STEPS.md`, `results/run1/` |
| `langgraph/` | RAG agent and demo SQL |
| `eval/questions.md` | 100 evaluation questions (40 dev / 60 test) |
| `distributed-vector-search-in-clickhouse-course-project-proposal.md` | the proposal |
