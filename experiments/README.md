# Experiments and evaluation report guide

This folder holds everything needed to repeat the experiments on the five-VM ClickHouse cluster, the raw data of the latest run (`results/run1/`), and a guide to turning it into the technical report. Start here if you are picking the work up.

- Manual, command-by-command version of every experiment: [`MANUAL_STEPS.md`](MANUAL_STEPS.md)
- Generated tables of the latest run: [`results/run1/SUMMARY.md`](results/run1/SUMMARY.md)
- Figures: `results/run1/plots/*.png`
- Plan and success criteria: [`../EXPERIMENT_PLAN.md`](../EXPERIMENT_PLAN.md); questions: [`../eval/questions.md`](../eval/questions.md)

## 1. What was run, and what each experiment answers

| ID | Script | Question | Status in `run1` |
|---|---|---|---|
| E1 | `e1_inventory.py` | What is stored where? Table and HNSW index size per replica, replica health, environment | done |
| E2 | `e2_retrieval.py` | How much faster is HNSW than an exact scan, and how much recall does it give up? Per embedding model, sweep of `ef` | done (200 held-out query papers per model) |
| E3 | `e3_concurrency.py` | Throughput and tail latency with 1 to 32 concurrent clients | done |
| E4 | `e4_failover.py` | Does the system keep answering when workers die? Graceful stop, power cut, one replica per shard, writes during an outage, whole shard lost | done, 6 scenarios |
| E5 | `e5_questions.py` | Run the 100 evaluation questions through both embedding models; how much do the models agree; build the labelling sheet | retrieval done, **labels missing** |
| (build time) | log copy in `results/load/` | HNSW build time | original load logs, not rerun (see limits) |
| E6 | `e6_pruning.py`, `build_papers_by_cat.py` | Shard pruning: does sharding by category let a filtered query skip a shard? | scripts written by a teammate, **not run in `run1`**; see `../presentation_notes.md` section 8 |

Not run yet: chat-model comparison (three models), fixed SQL tools vs model-written SQL (Mode B is not built), end-to-end agent scoring. These need the labels from E5 first.

## 1b. Repeated runs (run1, run2, run3)

The experiments were run three times under the names `run1`, `run2`, `run3` (`run_all.sh` runs E1 to E5 for the names you give it; `run_e6.sh` builds the category-sharded copy and runs E6). **Use the combined results for the report:** [`results/aggregate/AGGREGATE.md`](results/aggregate/AGGREGATE.md) has mean ± standard deviation across runs and error-bar figures (`results/aggregate/*.png`), made by `aggregate.py`. At its top is a short list of takeaways **written by Claude (an AI model) and not reviewed by the team**; they are in `results/aggregate/takeaways.md`, tagged solid / tentative / open, and should be verified against the tables before use. The numbers quoted in sections 4 and 5 below are from `run1` alone; where they differ, the aggregate is better (for example it shows one failed query at a graceful shutdown in `run2`, so "zero errors" is not strictly true).

## 2. Folder map

```
experiments/
  README.md            this guide
  MANUAL_STEPS.md      every experiment as plain commands (same steps the scripts take)
  common.py            shared helpers (connection, query vectors, settings, environment capture)
  e1_inventory.py ... e5_questions.py   one script per experiment
  score_labels.py      nDCG@10, Recall@10, MRR@10 once labels exist (paired bootstrap interval)
  make_plots.py        figures from the raw files
  summarize.py         SUMMARY.md from the raw files
  requirements.txt
  results/
    load/              original loader logs (index build times)
    run1/
      e1_inventory/inventory.json
      e2_retrieval/retrieval.csv, top10.json, run.json      one row per query and setting
      e3_concurrency/concurrency.csv, run.json
      e4_failover/<scenario>.json, run.json                 every query sample with timestamp
      e5_questions/question_runs.json, pool_key.csv
      logs/            console output of each run
      plots/           PNG figures
      SUMMARY.md
../eval/relevance_pool.csv   blinded candidate list for labelling (E5)
```

Raw files are the source of truth; `SUMMARY.md` and the plots are regenerated from them.

## 3. How to rerun

Setup once: `python3 -m venv experiments/.venv && experiments/.venv/bin/pip install -r experiments/requirements.txt`, then `export CLICKHOUSE_PASSWORD=...` (demo value in `docker/environmentals/ch-worker-1.env`). Start the five VMs and check the cluster (steps 0 and 1 of `MANUAL_STEPS.md`). Use a new run name for every run so old data is never overwritten:

```bash
P=experiments/.venv/bin/python; RUN=run2
$P experiments/e1_inventory.py     --stamp $RUN
$P experiments/e2_retrieval.py     --stamp $RUN --queries 200      # about 25 min
$P experiments/e3_concurrency.py   --stamp $RUN                    # about 5 min
SSHPASS=root $P experiments/e4_failover.py --stamp $RUN            # stops and starts VMs, about 15 min
$P experiments/e5_questions.py     --stamp $RUN                    # needs Ollama running
$P experiments/make_plots.py --stamp $RUN && $P experiments/summarize.py --stamp $RUN
```

Run them one after another, never at the same time: they share the same CPUs and would distort each other's latencies. `e4_failover.py` brings every VM back up at the end, also after Ctrl-C.

## 4. Results of `run1` (1.5M papers, 2 shards x 2 replicas)

Configuration during the run: worker VMs 4 vCPUs and 8 GiB each, containers limited to 4 CPUs and 8 GB, keeper VM 2 vCPUs and 4 GiB, ClickHouse 25.8, HNSW with bf16 quantization, vector index cache 4 GiB, all VMs on one physical host (Ryzen AI HX 370).

**Storage and build (E1 and the load logs).** Per replica: MiniLM 2.1 GiB table, 642 MiB HNSW index; Qwen3 4.8 GiB table, 1,569 MiB index. Index build took 15.0 min (MiniLM) and 18.6 min (Qwen3), all four workers building in parallel. Qwen3 costs about 2.3 times the disk and 2.4 times the index memory. Figure: `e1_storage_and_build.png`.

**HNSW vs exact scan (E2).** Figure: `e2_recall_latency.png`.

| Model | Exact scan p50 | HNSW p50 (ef=256) | Speed-up | Recall@10 at ef=16 / 64 / 256 |
|---|---:|---:|---:|---|
| MiniLM (384 d) | 210 ms | 13.8 ms | 15x | 0.954 / 0.993 / 0.999 |
| Qwen3 (1024 d) | 557 ms | 20.6 ms | 27x | 0.961 / 0.995 / 1.000 |

Recall here means agreement with the exact scan of the same model (ANN quality). It says nothing about whether the results are relevant to a human.

**Concurrency (E3).** Figure: `e3_concurrency.png`. One client gets 70 (MiniLM) and 48 (Qwen3) queries per second. Throughput saturates at about 115 and 83 queries per second around 4 to 8 clients; beyond that only latency grows (p95 480 ms at 32 clients for MiniLM, 650 ms for Qwen3). No errors. The load generator ran on the same host as the VMs, so the ceiling is partly shared CPU.

**Failover (E4).** Figures: `e4_failover_timelines.png`, `e4_recovery_times.png`. A client queried both models through the coordinator the whole time (about 55 queries per second).

| Scenario | Queries | Errors | Result |
|---|---:|---:|---|
| One worker, graceful shutdown | 4,781 | 0 | answers identical to the all-up answers; p50 unchanged (16 ms) |
| One worker, power cut (`virsh destroy`) | 4,965 | 0 | same |
| One replica in each shard | 4,800 | 0 | same |
| Writes during an outage (worker down) | 4,413 | 0 | all 83 insert batches (41,500 rows) accepted; after restart both replicas of each shard hold identical row counts (20,754 and 20,746) |
| Whole shard (both replicas) down | 1,506 | 1,033 | queries fail; the first one hangs until the 30 s client timeout, later ones fail in about 3 ms. With `skip_unavailable_shards=1` queries succeed but return only about 41 % of the true top 10 |

A restarted VM answered on HTTP about 14 to 15 s after the start command, and its replicas reported no delay at the same moment. This is the evidence for the claim "losing any single worker, or one worker per shard, is invisible to a client"; it is not evidence for losing a shard or the keeper.

**Question retrieval (E5).** MiniLM and Qwen3 return mostly different papers for the same question: on average 2.8 of 10 results are shared (`e5_model_agreement.png`). That disagreement is what the labels will adjudicate. Median cost per question: query embedding 13 ms (MiniLM) vs 40 ms (Qwen3); search 15 ms vs 21 ms.

## 5. Read this before writing claims

- **Latency numbers depend on this hardware.** VMs are 4 vCPUs each, the four workers share one physical machine, and they were warmed before measuring. Say so next to every number. If the report must reflect the planned 2 vCPU / 4 GiB workers, rerun with `WORKER_CPUS=2.0`, 2 vCPUs in virt-manager and `sync-env`, under a new run name.
- **Model latency differences are confounded.** Qwen3 has 1,024 dimensions and MiniLM 384, so its higher cost is partly the model and partly the vector size; do not credit it to one factor.
- **Rows read:** the `rows_read` column differs between models for HNSW (about 77k vs 40k). It comes from the server's query summary; do not use it as evidence without checking.
- **E2 uses held-out paper embeddings as queries,** not natural-language questions. It measures ANN fidelity only. Retrieval quality must come from E5 plus labels.
- **Failover outliers.** A few isolated queries took about 2 s (power-cut scenario, one-replica-per-shard scenario, and the whole-shard run). In two cases they happened before the failure was triggered, so they are most likely cold HNSW graph loads on a replica the warm-up had not touched, not failover cost. The data cannot separate the two; do not report "2 s failover detection".
- **"Unreachable after" and "in sync" timings** are the HTTP port closing and `system.replicas` reporting no delay or queue. The first is coarse (0.7 to 4.5 s); the second was true immediately after boot because the outage was short. Longer outages or heavier writes would show a real catch-up time.
- **Not tested, so not claimed:** losing the keeper VM (the coordinator is the single entry point and Keeper has one member), losing the physical host, two simultaneous failures within one run beyond the whole-shard case, failover during index build, and failover through the LangGraph agent.
- **Whole-shard scenario length:** the outage lasted about 3.5 minutes instead of 40 s because the partial-result probe waited on timeouts. This does not change the conclusion.
- **Index build time is from the original load,** not a rerun. `MANUAL_STEPS.md` step 2 shows how to rebuild on one replica to remeasure.
- **Recall was measured on 200 queries per model,** without confidence intervals; add a bootstrap interval (as in `score_labels.py`) before quoting small differences.

## 6. Suggested report structure

1. **Problem and design:** archive and search academic documents at scale; the architecture (2 shards x 2 replicas, keeper, coordinator, Ollama and LangGraph on the host). Diagram: `../project-setup.excalidraw`.
2. **Setup:** corpus (1.5M arXiv papers, seed 6231), the two embedding models and their query formats, index configuration, hardware, versions (from `SUMMARY.md` environment block).
3. **Storage and indexing cost** (E1, load logs): table and index size, build time.
4. **Vector search performance** (E2, E3): exact vs HNSW, recall/latency trade-off, concurrency.
5. **Fault tolerance** (E4): scenarios, timeline figure, recovery table, write path, limits.
6. **Retrieval quality of the embedding models** (E5 + labels): nDCG@10, Recall@10, MRR@10 with intervals, dev vs test. Fill this once labels exist.
7. **Agent evaluation** (Mode A vs B, three chat models): not run yet.
8. **Limitations and future work:** section 5 above, plus scaling beyond 2x2 and keeper redundancy.

## 7. Open work for whoever continues

1. **Label the questions.** Open `../eval/relevance_pool.csv` (1,716 candidate papers across 100 questions; model identity is hidden, the key is in `results/run1/e5_questions/pool_key.csv`). Fill `relevant` with 0 (no), 1 (relevant) or 2 (highly relevant), ideally by two people independently, and fill `rater`. Then run `python experiments/score_labels.py --split dev` while tuning and `--split test` once for the final numbers.
2. **Build Mode B** (model-written read-only SQL with a guard and a read-only ClickHouse user) and a script that runs the questions through Mode A and Mode B with each chat model (Ollama is already set up; `docker/README.md`).
3. **Optional reruns** at the 2 vCPU / 4 GiB worker size, and the extra failover cases listed above.
4. **Add the final numbers to the main README** once the report figures are settled.
