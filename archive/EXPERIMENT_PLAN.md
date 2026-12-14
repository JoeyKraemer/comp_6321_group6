# Experiment and evaluation plan

**Status:** Approved decisions are recorded in Section 8; remaining details are pending clarification.  
**Goal:** Identify the best practical embedding, chat model, retrieval/query strategy, and ClickHouse layout for semantic search over arXiv papers, using reproducible measurements rather than impressions.

## 0. Resolved decisions (2026-12-08)

These override any conflicting text further down this document.

- **Guest OS:** Fedora Server 45 on every VM; the host is Fedora.
- **Corpus:** the first 1.5M papers (1,500,000 corpus rows plus 1,000 held-out query papers). Manifests and Parquet are in `.embeddings/embedding_ab_1_5m/`. There is no full-snapshot or 1M study.
- **Embedding A/B:** MiniLM (`locusai/all-minilm-l6-v2`, 384 dims) versus Qwen3-Embedding (`qwen3-embedding:0.6b`, 1024 dims), practical arm, both embedded and queried through Ollama. No controlled-input arm exists at 1.5M yet. Each model has its own database (`arxiv_minilm`, `arxiv_qwen3`).
- **Topology:** four ClickHouse worker VMs (2 shards x 2 replicas) plus one keeper VM. The keeper VM also runs a data-less ClickHouse coordinator; LangGraph and the loader connect to it, so stopping any worker leaves the entry point alive.
- **Failover test:** stop one worker VM, keep the keeper VM running, rerun the same query through the coordinator.
- **Scaling beyond 2x2** (Stage 4) is deferred and out of the current scope.
- **Evaluation set:** 100 questions: `eval/questions.md`, 40 development and 60 held-out test, single reviewer.
- **Hardware:** AMD Ryzen AI HX 370 (Radeon 890M, 96 GB RAM). Timings in `RUNNING.md` and `HANDOFF.md` came from other hardware and do not apply. Measure Ollama speed on this machine in Stage 0 before fixing the number of repeats.
- **VM addresses:** workers `192.168.122.19`, `.130`, `.220`, `.184`; keeper/coordinator `192.168.122.150` (also in `scripts/vm-docker.sh`).

## 1. Decisions this work should answer

1. Which of MiniLM and Qwen3-Embedding gives the best retrieval-quality / cost trade-off on the 1.5M-paper corpus?
2. With a common maximum input budget of 8K tokens where the model supports it, how do retrieval quality, truncation, embedding time, storage, and index cost compare? How should MiniLM's shorter native limit be accounted for fairly?
3. Which Gemma 4, Qwen 3.8, and Qwen 3.5 chat variants work best with the full-corpus retrieval system for tool use, answer grounding, citations, and latency?
4. Does constrained, model-generated SQL improve question coverage or reliability compared with the current predefined LangGraph tools, and what is its latency/safety trade-off?
5. How do ClickHouse performance and end-to-end results change as worker count grows beyond the current 2x2 layout? (deferred; see Section 0)

The full usable source snapshot is the target corpus from the start of embedding experiments; there is no planned 1M-versus-full-corpus study. The raw source is described in the repository as about 5.7 GB; the notebook must measure usable rows and generated output size.

## 2. Baseline and project constraints

- Prior timings in `RUNNING.md`, `HANDOFF.md`, and benchmark CSVs were gathered under restricted hardware conditions. Treat them only as historical context—not as the new baseline and not as expected performance.
- **Establish a fresh baseline** in Stage 0 by inventorying the actual hardware and software, identifying the reported 3-worker ClickHouse configuration and its exact node/shard/replica topology and resource limits, and repeating baseline measurements under the hardware available for this study. State clearly which earlier benchmark numbers are not comparable.
- The existing notebook uses `sentence-transformers` MiniLM, `title + newline + abstract`, and a 256-token cap. The linked [Ollama MiniLM package](https://ollama.com/locusai/all-minilm-l6-v2) reports a 512-token context. Verify the exact runtime's vector dimension, tokenizer/truncation, normalization and behavior before choosing the baseline implementation; do not mix incompatible implementations in one index.
- Apply a shared **8,192-token maximum input ceiling** to all embedding experiments. This is a maximum allowed budget, not a guarantee that a model can consume that much: MiniLM's effective context is shorter. Report actual text coverage and truncation. For a strict model-only comparison, include a controlled arm using a common text span that all candidates can accept; separately report the practical arm using each model up to its verified limit, capped at 8K.
- The workload is arXiv titles and abstracts, not full paper PDFs. Count tokens with each model's tokenizer when available; tokenizers differ, so report coverage in both tokens and characters/words.
- Each embedding model / inference version must have its own corpus vectors, query vectors, manifest, ClickHouse table/index, and results. The current loader/benchmark assumptions about 384 dimensions must be made configurable or otherwise safely support each model's measured output dimension.
- Repository descriptions differ by environment: the main Docker Compose deployment has four ClickHouse nodes (2 shards × 2 replicas), while the separate benchmark cluster has three ClickHouse nodes. The user reports a current 3-worker setup. Stage 0 must inventory the actual running environment and define “worker” precisely before fixing the 3-to-6 configurations. Replicas duplicate shard data primarily for availability; they are not equivalent to adding shards or independent compute capacity.
- Full-corpus size, rows, and resulting Parquet/index/RAM requirements are unknown until measured. Preserve the current corpus and tables; build new outputs and tables separately.

## 3. Candidate models and references

Links are included so exact model family and Ollama packaging can be checked. Freeze the exact Ollama tag/digest used at run time; `latest` can change.

### Embedding models

| Candidate | Ollama reference / proposed ID | Published context and output details to verify on the selected tag | Role |
|---|---|---|---|
| MiniLM baseline | [locusai/all-minilm-l6-v2](https://ollama.com/locusai/all-minilm-l6-v2) / `locusai/all-minilm-l6-v2` | Ollama page reports 512-token context; expected 384 dimensions | Small, fast baseline; verify Ollama output against existing notebook vectors |
| Qwen3 Embedding | [qwen3-embedding](https://ollama.com/library/qwen3-embedding) / `qwen3-embedding:0.6b` | Qwen family supports long input; 0.6B is listed at 32K by one tag; expected output dimension must be measured | Dedicated retrieval model candidate |

Use **8,192 tokens as the common upper bound** in the practical arm. Models with a smaller native limit receive as much input as they actually support; do not claim identical text coverage. Also run a controlled-input arm capped to the common reliably supported span. Freeze exact tag/digest, runtime, tokenizer/model metadata, input template, normalization, output dimension, and query instruction prefix in each manifest. If a model requires a query instruction, use its documented query-side instruction consistently and record it.

### Chat models

| Family | Candidate ID | Ollama reference | Notes |
|---|---|---|---|
| Gemma 4 | `gemma4:e4b` or `gemma4:12b` | [Gemma 4 library](https://ollama.com/library/gemma4) | Native tool calling advertised; choose exact size after hardware inventory. |
| Qwen 3.8 | `qwen3.8:27b` | [Qwen 3.8 library](https://ollama.com/library/qwen3.8) | Ollama lists 27B, about 18 GB download, with tool capability; verify memory headroom. |
| Qwen 3.5 | `qwen3.5:9b` (optionally `qwen3.5:4b`) | [Qwen 3.5 library](https://ollama.com/library/qwen3.5) | Include as the existing project model family and a speed/quality point. |

Exact variants should be finalized after recording the Ollama host's RAM, GPU/VRAM, operating system, and available disk. Model downloads and inference memory are not the same; leave memory headroom for ClickHouse. Use local models for the main controlled comparison. Any cloud model test is a separate track and must be labelled as such.

## 4. Experimental design: staged, not an unmanageable full factorial

A full cross-product of 2 embedding models × 3 chat families × 2 retrieval modes × multiple worker counts would create many expensive runs and make diagnosis difficult. Use these stages to change one major factor at a time, then cross only the finalists. Embedding experiments target the full usable corpus directly; a 1M corpus is not an experimental phase.

### Stage 0 — Freeze the setup and build an evaluation set

1. Record hardware and software: CPU model/core count, RAM, GPU/VRAM, disk, OS, Ollama version, ClickHouse version/config, Docker limits, and whether models are local/cloud.
2. Snapshot the current working tree and existing data/results. Do not overwrite the current corpus or index; keep each experiment's artifacts in a separate directory/database/table.
3. Record the existing corpus for preservation and reference, but use the **full usable arXiv source snapshot** as the experiment corpus. Record source checksum, usable row count, date range, exact paper IDs, and dataset version.
4. Create a local Jupyter notebook deliverable, based on `embeddings/kaggle_embed_arxiv.ipynb`, that processes the entire usable snapshot in restartable chunks, writes separate per-model Parquet outputs, held-out queries, token-coverage information and manifests, and does not hold every parsed paper in memory. Use locally available accelerators where possible and record hardware/runtime details.
5. Create a fixed natural-language evaluation set of **100 questions**, stratified across broad research topics and arXiv categories. Include straightforward semantic questions, paraphrases/synonyms, category/date filters, comparison questions, aggregation questions, ambiguous questions, and questions expected to return no strong match.
6. For each question, establish relevant paper IDs (ideally 3–10) through human judgment. The user will be the single reviewer; disclose this limitation, and blind the reviewer to model identity when scoring generated answers where practical. Split questions into development/tuning and held-out test sets; do not tune on the final test set.
7. Include held-out paper queries in the notebook for reproducible nearest-neighbor tests, but do not treat self-nearest-neighbor recall alone as answer relevance. Ensure held-out query papers are excluded from the searchable corpus.

**Gate:** do not compare model “quality” until all candidates can generate valid vectors, their output dimensions and input truncation are verified, and the evaluation set is frozen.

### Stage 1 — Full-corpus embedding A/B/C test and notebook deliverable

Run all embedding candidates against the full usable arXiv snapshot. The notebook itself is a required deliverable and the reproducible generation tool, not merely a later optional scaling step.

Use two input policies, both with an **8K-token ceiling**:

- **Controlled-input arm:** same title/abstract text span for each model, capped to the shortest reliably supported token budget. Since MiniLM's effective maximum is below 8K, this arm isolates model behavior using comparable input coverage.
- **8K-capped practical arm:** feed each model title + abstract up to 8,192 tokens or its lower verified native/runtime maximum. This gives each model its best practical input within the shared ceiling. Report coverage and truncation by tokenizer and by raw text length. MiniLM's shorter coverage is an intrinsic limitation, not something to hide or synthetically extend.

Notebook requirements:

1. Read the Cornell arXiv JSONL snapshot and select every usable paper deterministically, preserving a stable paper-ID set and an auditable count of skipped/malformed records.
2. Avoid accumulating the full corpus as Python objects. Process in bounded chunks, encode in batches, write each chunk to a temporary Parquet file and atomically rename it when complete. Record completion/checksum metadata so interrupted runs can safely resume without silently skipping incomplete chunks.
3. Run the embedding models in separate, clearly configured runs (or sequential notebook sections that unload the prior model), saving each model's corpus vectors and query vectors separately. Keep text cleaning, title/abstract composition and paper selection the same.
4. Save held-out benchmark queries outside the corpus with stable IDs/seed. Also write a manifest containing exact Ollama/model tag and digest, runtime/library versions, tokenizer/context/truncation policy, input-text policy, dimensions, normalization, dtype, accelerator, batch/chunk sizes, corpus/query counts, source checksum and output file checksums.
5. Validate output dimension, finite values, norms, duplicate/missing IDs, full chunk coverage, held-out exclusion, actual input token counts/truncation, and sample query/corpus embeddings before marking a model run complete.
6. Do not embed abstract text beyond the specified input limit. The project corpus is titles and abstracts; the 8K cap is not a request to ingest full paper PDFs.

For each model and input arm:

1. Embed the frozen natural-language questions with the same model and documented query-side format. Also retain held-out-paper queries.
2. Load into isolated ClickHouse tables using the same ClickHouse version, comparable schema apart from measured vector dimension, selected worker configuration, quantization and index parameters. Build separate HNSW indexes.
3. Compare approximate HNSW retrieval against exact vector search for each model's vectors. Exact-vs-ANN recall measures index approximation, not semantic correctness.
4. Evaluate semantic relevance against human labels using Recall@10, Precision@10, MRR@10, and nDCG@10. Report macro averages, per-question/topic results, and paired confidence/bootstrap intervals.
5. Measure embedding throughput and wall-clock time; model-load time; full corpus/query generation time; output size; insert, merge and index-build time; index size/dimension; warm/cold HNSW p50/p95; exact-scan p50/p95; rows read; and peak RAM/VRAM.
6. Run timed queries under the same warm-up and concurrency policy, randomize or balance order, and repeat at least 3 batches. Report medians and p95, not only best runs.

**Primary embedding decision:** rank human-labelled nDCG@10 / Recall@10 first, then compare p95 latency, full-corpus embedding/index cost, memory and storage. Report controlled-input and 8K-capped practical results separately; do not attribute a text-coverage gain solely to the embedding architecture.

### Stage 2 — Chat-model comparison with a fixed retrieval backend

Use the winning embedding/index from Stage 1 for the main comparison. Keep retrieval results deterministic and constant across chat models so the LLM comparison is not confounded by different retrieved papers. Use local Ollama candidates from Gemma 4, Qwen 3.8, and Qwen 3.5 families; select exact variants against available hardware. Cloud inference is excluded from the primary comparison. Run this stage on the 2x2 four-worker configuration first. If Stage 4 identifies a materially different worker configuration, rerun the timing portion at that configuration; model answer quality and citation scoring need not be repeated if retrieved paper sets and prompts remain identical.

For each question and model:

1. Run the same system prompt, context budget, top-k, abstract clipping, temperature (0 if supported), and tool definitions.
2. Disable or standardize reasoning/thinking mode; if a model cannot be made comparable, record its setting and treat it as a separate condition.
3. Execute each question multiple times (at least 3 for nondeterministic settings); randomize model order to reduce thermal/load bias.
4. Save full prompts/responses, tool calls and arguments, retrieved IDs, token counts if available, model tag/digest, wall-clock timings, and resource samples. Redact secrets.

Score:

- **Answer correctness/grounding:** blinded human rubric (0–4): factual correctness, supported by retrieved material, coverage/relevance, and appropriate uncertainty. Report dimensions separately and a combined score.
- **Citation precision and recall:** cited sources must exist in the retrieved result; verify whether citations support the claims and whether relevant retrieved sources were cited.
- **Tool behavior:** correct tool selected, required tool called, arguments valid, filters/date interpreted correctly, unnecessary calls, and successful completion rate.
- **Latency:** model time-to-first-token if available, total chat generation time, embedding time, ClickHouse time, and end-to-end p50/p95. Separate model generation from database time.
- **Resources:** peak RAM/VRAM, model load time, tokens/sec, model storage footprint, and failures/OOMs.

Report quality and speed separately. Do not reduce all dimensions to one score unless weights are specified in advance.

### Stage 3 — Fixed tools versus model-generated SQL

Compare two LangGraph modes using the same chat model(s), embedding/index, question set, and output rubric:

- **Mode A, current fixed tools:** predefined Python tools call parameterized retrieval SQL in `langgraph/retrieval.py`.
- **Mode B, constrained SQL generation:** model produces a read-only SQL query for an explicitly exposed schema; application validates and executes it. The application still creates query embeddings and binds them as parameters—do not ask the model to invent vector literals.

Safety and execution requirements for Mode B:

- Use a dedicated ClickHouse account with read-only grants limited to the necessary database/tables.
- Accept only a single parsed `SELECT` (or explicitly approved `EXPLAIN`); reject DDL/DML, multiple statements, system tables, file/network functions, and unapproved tables/functions.
- Enforce LIMIT, maximum execution time, memory limits, and query quotas; parameterize values where possible. Log the SQL, validation outcome, exception, rows read, and query duration.
- Validate vector-search SQL against known ClickHouse 25.8 HNSW requirements; record whether the index was used or the query fell back to a scan. Keep a human approval/dry-run path during initial testing.

Metrics: answer scores above; SQL parse/validation success; execution success; result relevance; schema/table/column errors; unsafe-query rejection; unnecessary full scans; ClickHouse rows read and server time; total latency; retries/repair attempts; and rate of answers unsupported by SQL results.

Use a paired comparison. A generated-SQL win requires higher task coverage without a material drop in correctness/safety or a disproportionate increase in latency and failures. Never execute unconstrained model SQL against the existing write-capable account. Run Stage 3 initially at the 2x2 four-worker configuration. At the selected final node count, repeat SQL execution/latency measurements for the finalists; repeat correctness scoring only if returned rows or query behavior changes.

### Stage 4 — ClickHouse worker-scale experiment (deferred)

> **Deferred (2026-12-08):** the current scope is the 2x2 four-worker layout plus keeper/coordinator. The design below is kept for later; its "3-worker" and "3 to 6" wording predates the decision to start from 4 workers, and the replica layout for larger clusters is still undecided.

The user reports a current 3-worker setup, but repository configurations document a four-node main cluster (2 shards × 2 replicas) and a separate three-node benchmark cluster. Stage 0 must identify which is active and define worker as a ClickHouse node, distinguishing nodes from shards and replicas. Use **one ClickHouse node per VM** so the unit stopped in failover is an actual VM, not a container. The deployment uses one reusable worker Compose file and one Keeper Compose file under `docker/vms/`; configure the worker per guest through `.env`. Ollama and LangGraph have a separate host Compose project. For the course failover demonstration, use **four ClickHouse worker VMs** arranged as 2 shards × 2 replicas, plus a **fifth VM for a single ClickHouse Keeper service**. Keep Keeper running while shutting down one worker VM; its shard's other replica should serve queries. This demonstrates ClickHouse guest-level failover but leaves Keeper as a coordination single point of failure. A three-member Keeper quorum across separate VMs is an optional stronger experiment that must be configured and tested independently. All VMs still share the same physical host, so this is not physical-host failure tolerance. The 3/4/5/6 worker performance series is separate: use one VM per ClickHouse node and hold per-VM resources constant. Use one replica per shard in that scaling series (N worker VMs = N shards) to isolate adding shards/workers from adding replicas; evaluate the four-node replicated topology separately for failover.

1. Establish fresh baselines for the VM failover topology and worker-count benchmark separately, under available hardware and the full-corpus finalist embedding. The failover demonstration uses four worker VMs (2 shards × 2 replicas) plus a fifth VM running one Keeper service; it demonstrates tolerance of one ClickHouse guest failure, not Keeper failure. The performance experiment compares 3/4/5/6 worker VMs, each hosting one ClickHouse node, with precisely documented topology and fixed per-VM resources. Do not substitute historical `RUNNING.md`/`HANDOFF.md` timings.
2. For the performance series, use one replica per shard so N worker VMs correspond to N shards; this isolates adding shards/workers from adding replicas. Keep ClickHouse version, full corpus, embedding model, vector dimension, quantization, index/search parameters, query list, concurrency, cache policy, and per-VM resource limits fixed across 3/4/5/6-node runs.
3. Measure warm and cold search, one-client and concurrent load; capture p50/p95 latency, throughput/QPS, recall, rows read, index build time, insert/merge time, CPU, RAM, disk/network I/O, and per-worker resource distribution.
4. Record VM placement and host sharing. The four-VM failover demo can show a guest-level outage while remaining vulnerable to physical-host failure. For the 3/4/5/6 performance series, distinguish nodes placed in separate VMs on this one host from nodes placed on independent physical hosts; VMs on one host still contend for shared CPU, memory bandwidth, disk, and network. Claim independent scale-out only if resources are on separate physical hosts (or clearly qualify the VM-only results).
5. Treat replicas separately from shard/worker count. If the 3-to-6 change adds replica-only capacity, evaluate availability/failover and read scaling separately; do not claim increased sharded data parallelism.
6. Compare performance and resource cost, not only raw latency: saturation, throughput under concurrency, p95 tail behavior, per-worker utilization, index memory, and total infrastructure footprint all matter.

#### Should Stages 2 and 3 be repeated at 4–6 workers?

**Partly.** More ClickHouse workers can change database time and end-to-end latency, throughput, and possibly execution plans, but should not intrinsically change a chat model's language quality when it receives the same retrieved papers. Avoid multiplying every expensive model run by every worker count:

- Run the complete answer-quality/tool-selection comparison in Stage 2 at the fresh, 2x2 four-worker baseline (after resolving which environment this refers to), with the same deterministic retrieved results across models.
- At 4, 5, and 6 workers, first replay the same retrieval/SQL workload without LLM generation. This isolates infrastructure effects.
- At the selected best worker count, rerun end-to-end latency for the top chat-model finalist(s) and both query modes. Record embedding, ClickHouse, LLM, and total time separately.
- Repeat answer/citation judgments only if worker changes alter returned rows, ordering, errors, or completeness. If results are identical, database-only and end-to-end timing reruns are sufficient; the existing quality judgments remain valid.
- If workers are allocated additional CPU/RAM that also lets Ollama run differently, keep Ollama resources constant or identify that as a separate combined-system condition.

**Primary ClickHouse decision:** select a worker count that improves the target latency/throughput at acceptable p95, recall, cost, and resource use. Be explicit about same-host limits and any multi-host evidence.

## 5. Fairness, repeatability, and analysis rules

- Freeze and version datasets, query IDs/text, relevance judgments, prompts, model tags/digests, software versions, and configurations.
- Stage 1 and the notebook use the full usable source snapshot; there is no 1M-paper experimental stage.
- The VM deployment Compose setup is in `docker/vms/` (one Compose project per guest); LangGraph and Ollama run in `docker/compose/` on Fedora.
- Change one factor at a time in Stages 1–4; only cross finalists after individual effects are understood.
- Use the same questions and judged relevant papers across embedding and chat conditions. Use paired statistics (same question across conditions); report counts, medians, p95, variation, and confidence intervals where practical.
- Separate server-side ClickHouse time, query-embedding time, LLM generation time, and end-to-end user-perceived time.
- Separate retrieval quality, ANN approximation recall, answer quality, SQL safety, and infrastructure performance. They are different outcomes.
- Report hardware contention, cold/warm methodology, failed runs, omitted queries, and all deviations. Preserve raw CSV/JSONL logs; plots must be generated from those raw data.
- Avoid testing all models concurrently on the same machine. Stop unrelated ClickHouse clusters and control background jobs during measurements.

## 6. Evaluation criteria and proposed success bars

These are **proposed thresholds for approval**, not claims that the system already meets them.

| Area | Required measures | Proposed acceptance bar for a recommended configuration |
|---|---|---|
| Embedding retrieval | nDCG@10, Recall@10, MRR@10 vs human judgments; ANN Recall@10 vs exact; truncation coverage | Quality improvement is paired and reproducible; ANN Recall@10 at least 0.95 unless a documented latency/storage trade-off is approved |
| Chat answers | Blinded correctness/grounding score; citation precision/recall; answer completion | No material grounding/citation regression versus baseline; all numeric claims reported with sample size and uncertainty |
| Tool / SQL reliability | correct tool/query, execution success, invalid SQL, unsafe blocked, scans/repairs | 100% of explicitly unsafe test statements rejected; no execution outside the allowed read-only schema; report success rates and failure cases |
| Latency | p50/p95 component and end-to-end; QPS under concurrency | State target after hardware is known; no speedup claim based solely on an isolated best run |
| Capacity / scale | throughput, p95, CPU/RAM/disk, index build and storage | Demonstrated under fixed, recorded per-worker resources; same-host and multi-host findings clearly separated |
| Reproducibility | manifests, scripts, raw runs, plots, environment | Another run can reproduce the corpus subset, settings, metrics, and plots from committed instructions without overwriting the baseline |

## 7. Expected deliverables

1. A restartable, chunked Jupyter notebook that embeds the full usable arXiv snapshot, plus separate reproducible corpus/query outputs and manifests for each model and input policy.
2. A frozen 100-question set, relevance labels, scoring rubric, and human evaluation sheet (single reviewer; limitation disclosed).
3. Raw results tables (CSV/JSONL) for embeddings, database retrieval, chat answers, SQL behavior, and worker-scale tests (deferred).
4. Generated plots: relevance/latency trade-off; truncation versus quality; embedding/index cost; chat quality versus end-to-end latency; fixed-tools versus generated-SQL success/safety/latency; worker-count throughput and p95.
5. A concise results report with recommended configuration, trade-offs, limitations, full-corpus outcome, and reproducibility details.

## 8. Approval checklist

Remaining implementation details can be clarified later. Approval decisions were gathered **one question at a time in chat**; the checklist below records those decisions.

- [x] Embedding candidates (MiniLM, Qwen3-Embedding), 8K common ceiling, and controlled-input arm — approved.
- [x] Human-judged evaluation set: 100 questions; user will be the single reviewer. Report single-reviewer limitation.
- [x] Test local Ollama Gemma 4, Qwen 3.8, and Qwen 3.5 families; select exact variants after hardware inventory; cloud inference excluded.
- [x] Compare fixed tools versus guarded, read-only model-generated SQL; require SQL validation and a restricted ClickHouse account.
- [x] Use five Fedora Server VMs: four ClickHouse workers (2 shards × 2 replicas) plus one Keeper VM; run Ollama and LangGraph as Docker containers locally on Fedora. Keep per-VM Compose files under `docker/vms/`. Separately benchmark 3–6 worker VMs with one replica per shard and documented resources. State that same-host VMs do not protect against physical-host failure.
- [x] Preserve existing corpus/index and benchmark outputs; isolate new model/policy outputs and ClickHouse tables.
- [x] Full-corpus embedding notebook will target local Jupyter; chunked/resumable outputs and local hardware/accelerator details are required.
- [x] Main chat-model comparison is local Ollama only; cloud inference excluded.
