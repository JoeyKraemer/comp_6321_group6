# How to run everything

A step-by-step guide for the whole project: setup, loading the data, running
the agent and the demo, switching the LLM, and making more embeddings.
Commands are for **Windows PowerShell**; Linux/macOS notes are given where
they differ. For background and results, see `HANDOFF.md`.

| When | Section |
|---|---|
| Once per machine | [1. One-time setup](#1-one-time-setup) |
| Once (or when the data changes) | [2. Get the data](#2-get-the-data), [3. Load it into the cluster](#3-load-it-into-the-cluster) |
| Every session | [4. Start the cluster](#4-every-session-start-the-cluster) |
| Using it | [5. Run the agent](#5-run-the-agent), [6. SQL demo in the Play UI](#6-sql-demo-in-the-play-ui) |
| Changing things | [7. Change the LLM](#7-change-the-llm), [8. More or different embeddings](#8-more-or-different-embeddings) |
| Other | [9. Benchmarks](#9-benchmarks), [10. Stop and reset](#10-stop-and-reset), [11. Troubleshooting](#11-troubleshooting) |

**Running `cluster.sh` on Windows:** it is a bash script. Run it through Git
Bash, not plain `bash` (in PowerShell, `bash` is WSL, which does not see
Docker Desktop the same way):

```powershell
& "C:\Program Files\Git\bin\bash.exe" ./cluster.sh <command>
```

On Linux/macOS: `./cluster.sh <command>`. Commands:
`up | init | load | warm | test-failover | status | down`.

---

## 1. One-time setup

**Install:**
- Docker Desktop (give it at least 16 GB of RAM in *Settings → Resources* if it asks)
- Python 3.13
- Git, which includes Git Bash
- Ollama (<https://ollama.com>), only if you want the local LLM

**Python environment.** One virtual environment at the repository root, used
for everything:

```powershell
cd <path>\comp_6321_group6
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r langgraph\requirements.txt -r scripts\requirements-load.txt
```

- If activation fails with "running scripts is disabled", run
  `Set-ExecutionPolicy -Scope Process Bypass`, then activate again.
- Activate it in **every new terminal**: the prompt starts with `(.venv)`
  when it is active. Without it, you get `ModuleNotFoundError: No module named 'langchain_core'`.
- For the benchmarks, also run `pip install -r bench\requirements.txt`.

**LLM model** (local option):

```powershell
ollama pull qwen3.5:9b
ollama list
```

**Agent settings file:**

```powershell
copy langgraph\.env.example langgraph\.env
```

The defaults (Ollama, `qwen3.5:9b`, ClickHouse password `clickhouse`) work as
they are. `.env` is git-ignored: put API keys there, never in `.env.example`.

---

## 2. Get the data

The agent needs the arXiv papers **with their embeddings** (384 numbers per
paper, made with `all-MiniLM-L6-v2`). Pick one option.

### Option A: download the team's copy (fastest)

1. Download the shared Kaggle dataset (1.9 GB): `papers-000.parquet` to
   `papers-019.parquet`, `queries.parquet` and `manifest.json`. Use the
   dataset page's *Download* button, or the Kaggle CLI:
   ```powershell
   pip install kaggle
   kaggle datasets download -d <owner>/<dataset-name> -p D:\arxiv\arxiv_embedded --unzip
   ```
2. Put the files in one folder, e.g. `D:\arxiv\arxiv_embedded`.

### Option B: make the embeddings yourself on Kaggle (about 1 hour)

A laptop CPU would take about 17 hours for 1M papers. A free Kaggle GPU takes
about 50 minutes. The notebook is `embeddings/kaggle_embed_arxiv.ipynb`
(on the `benchmarks` branch until it is merged).

1. Kaggle → *Create* → *Import Notebook* → upload `kaggle_embed_arxiv.ipynb`.
2. *Add Input* → search **Cornell-University/arxiv** → add it.
3. *Settings*: *Accelerator* **GPU T4 x2**, *Internet* **on**. This needs a
   phone-verified Kaggle account.
4. *Save Version* → *Save & Run All (Commit)*. It runs in the background,
   so you can close the browser.
5. When it finishes, download the output from the notebook's *Output* tab, or:
   ```powershell
   kaggle kernels output <your-username>/<notebook-slug> -p D:\arxiv\arxiv_embedded
   ```

### Check the files (either option)

```powershell
python embeddings\verify_embeddings.py D:\arxiv\arxiv_embedded
```

This checks sizes, normalization and duplicates, and re-embeds 100 papers
locally to confirm the vectors match.

> `scripts/generate_embeddings.py` (on the `embedding-generation` branch)
> embeds papers *inside* the cluster. It works for the 1,000-paper JSON
> sample, but it is far too slow for 1M papers and does not work once the
> HNSW index exists. Use the Kaggle files instead.

---

## 3. Load it into the cluster

Needs about 15 minutes, once:

```powershell
& "C:\Program Files\Git\bin\bash.exe" ./cluster.sh up
python scripts\load_embedded.py D:\arxiv\arxiv_embedded --recreate
& "C:\Program Files\Git\bin\bash.exe" ./cluster.sh warm
```

| Step | What it does | Time |
|---|---|---|
| `cluster.sh up` | Starts 4 ClickHouse nodes (2 shards × 2 replicas), Keeper and the `langgraph` container; creates the tables | 1–2 min |
| `load_embedded.py --recreate` | Drops and recreates the paper tables, inserts all Parquet files through the Distributed table, merges each shard, builds the HNSW index on every replica | ~15 min |
| `cluster.sh warm` | Loads the HNSW index into memory on all 4 nodes | ~2 s |

- `--recreate` **deletes the existing papers.** Leave it out only to *add*
  new files (see section 8).
- `--quantization` picks how the index stores numbers: `bf16` (default, best
  trade-off), `f32`, `f16` or `i8`.
- At the end it prints rows and index size per node. Expect about 500k rows
  per node and a ~428 MiB index.

Do **not** run `cluster.sh load` after this: it loads the small JSON sample
without embeddings, which fails once the index exists.

---

## 4. Every session: start the cluster

The data stays in Docker volumes between restarts, so you do not load again.

```powershell
docker ps
```

If the `clickhouse-1..4` and `clickhouse-keeper` containers are not listed,
start them, then warm the index:

```powershell
& "C:\Program Files\Git\bin\bash.exe" ./cluster.sh up
& "C:\Program Files\Git\bin\bash.exe" ./cluster.sh warm
```

**Always warm after a restart** (laptop, Docker Desktop or `test-failover`).
Otherwise the first search on each node takes up to 16 s while it loads the
index.

`warm` prints the index size held in memory per node. Seeing `755.82 MiB` on
all four means it is ready. To check without loading anything, run:

```powershell
docker exec clickhouse-1 clickhouse-client --password clickhouse -q "SELECT hostName(), formatReadableSize(value) FROM clusterAllReplicas('comp6321_cluster', system.metrics) WHERE metric = 'VectorSimilarityIndexCacheBytes'"
```

---

## 5. Run the agent

Always run from **inside the `langgraph` folder**, with the virtual
environment active. From the repository root, the `langgraph/` folder hides
the `langgraph` Python package.

```powershell
cd langgraph
$env:PYTHONIOENCODING = "utf-8"     # stops titles with special characters from crashing the print
```

| What | Command |
|---|---|
| One question | `python chat.py "papers about HNSW memory use"` |
| Interactive chat (`new` resets, `quit` exits) | `python chat.py` |
| One question, saved to a file | `python -u chat.py "your question" \| Tee-Object -FilePath demo_answer_1.txt` |
| Web UI (LangGraph Studio) | `langgraph dev`, then open the Studio link it prints |

The Docker `langgraph` container already serves the same agent on port 2024.
In Studio, use `https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024`.
Stop that container (`docker stop langgraph`) before running `langgraph dev`
on the host, since both use port 2024.

**What you see:**

```
Model: ollama / qwen3.5:9b
  -> search_papers({'query': '...', 'k': 10})          the tool the LLM chose
  <- (ClickHouse scanned 68000 rows ... in 80 ms)      the cluster's reply
...answer with [1], [2] citations and a Sources list...
  [540.2s total]
```

**How long it takes:**
- With Ollama on a laptop CPU, an answer takes **7–11 minutes**: the LLM
  thinks before and after the search. The ClickHouse part takes under 1 second.
- With the Anthropic provider (section 7), it takes a few seconds.

**Questions that show each tool:**

| Question | Tool |
|---|---|
| "What are recent approaches to memory efficient vector similarity search?" | `search_papers` |
| "Find cs.DB papers since 2025 about vector indexes in databases" | `search_papers_in_categories` (hybrid filter) |
| "Which research areas work on reinforcement learning for robots?" | `research_areas_for_topic` (GROUP BY) |

Saved `demo_answer_*.txt` files are for you. Do not commit them.

---

## 6. SQL demo in the Play UI

This shows the same searches without an LLM, with timings, in seconds.

1. Open <http://localhost:8123/play> (user `default`, password `clickhouse`).
2. Paste in all of `langgraph/demo_sql/all_demo_queries.sql`.
3. Click inside **one** query and press **Ctrl+Enter**. The Play UI runs only
   the query under the cursor.

| Query | Shows |
|---|---|
| 6 | Papers per shard and replica (cluster layout) |
| 1 | Search with the HNSW index: ~0.07 s, ~68k rows read |
| 2 | The same search as an exact scan: ~0.9 s, 1M rows read, same results |
| 3 | Vector search + category and date filter |
| 4 | Vector search + `GROUP BY` category |
| 5 | "More like this paper" (from a stored paper's vector) |

To use your own topic and category, regenerate the files:

```powershell
cd langgraph
python make_demo_sql.py "graph neural networks" cs.LG
```

When typing your own vector queries by hand:
- Add `SETTINGS prefer_localhost_replica = 0`, or one shard skips the index.
- Order by the raw `cosineDistance(embedding, ...)`, not a rounded value.

---

## 7. Change the LLM

Settings live in `langgraph/.env`. Edit the file, then rerun `chat.py`. For
the Docker container, also run `docker compose restart langgraph`.

### A different Ollama model

1. The model **must support tool calling.** On <https://ollama.com/search>,
   look for the **tools** tag.
2. Download it and point `.env` at it:
   ```powershell
   ollama pull <model>:<tag>
   ```
   ```
   LLM_PROVIDER=ollama
   LLM_MODEL=<model>:<tag>
   ```
3. Try it once without editing `.env`:
   ```powershell
   $env:LLM_MODEL = "<model>:<tag>"; python chat.py "papers about HNSW"
   ```
   Remove the override with `Remove-Item Env:LLM_MODEL`.

**Choosing a size.** On a CPU, speed depends on model size:
- A 3–4B model answers several times faster than the 9B default but follows
  the instructions less reliably: it may skip citations or pick the wrong tool.
- Models above ~14B are too slow on a laptop without a GPU, and with the
  cluster running they may not fit in RAM.

**Other speed-ups:**
- Keep `LLM_THINKING=false`.
- Lower `ABSTRACT_CHARS` (e.g. 300) and `DEFAULT_TOP_K` (e.g. 3), which
  shortens what the model reads.

### A hosted model (Anthropic)

This takes seconds per answer and needs an API key from
<https://console.anthropic.com>. In `langgraph/.env`:

```
LLM_PROVIDER=anthropic
LLM_MODEL=claude-haiku-5-5
ANTHROPIC_API_KEY=<your key>
ANTHROPIC_EFFORT=low
```

Keep the key only in `.env`, which is git-ignored.

---

## 8. More or different embeddings

### More papers (same model)

1. In the notebook's *Settings* cell, raise `N_PAPERS`, e.g. `2_000_000`. It
   takes the most recent papers by first-version date, so the new set
   includes the current million. The notebook prints how many usable papers
   the snapshot has.
2. Run it on Kaggle and download it as in section 2, into a **new, empty
   folder**.
3. Reload from scratch:
   ```powershell
   python scripts\load_embedded.py D:\arxiv\arxiv_embedded_2m --recreate
   & "C:\Program Files\Git\bin\bash.exe" ./cluster.sh warm
   ```

Use `--recreate` here. The new files repeat the old papers, and the table
does not remove duplicates.

**Rough cost per million papers:**

| What | Cost |
|---|---|
| Embedding on Kaggle | +50 min |
| Disk | +1.9 GB |
| Load and index | +15 min |
| Index in memory | +750 MiB **on each of the 4 nodes** |

The index cache is capped at 2 GiB per node
(`vector_similarity_index_cache_size` in `clickhouse/config.xml`). That fits
about 2.5M papers. Above that, raise the cap, and check that the laptop and
Docker have the RAM: 4 nodes × the index size, plus Ollama.

### Adding only new papers (no reload)

1. Make Parquet files that hold only papers not yet loaded, with the same
   columns and model.
2. Put them in their own folder and run the loader **without** `--recreate`:
   ```powershell
   python scripts\load_embedded.py D:\arxiv\new_papers
   ```

It appends the rows, then rebuilds the index over the whole table, so it
still takes about as long as a full index build.

### A different embedding model

Every vector must come from the same model, because a query vector is only
comparable with paper vectors of the same model. Changing the model means:

1. Re-embed **all** papers (notebook: `MODEL_NAME`).
2. Set `EMBEDDING_MODEL` and `EMBEDDING_DIM` in `langgraph/.env`.
3. Change `DIMENSIONS` in `scripts/load_embedded.py` (and in the `bench/`
   scripts) if the dimension is not 384.
4. Reload with `--recreate`, then regenerate the demo SQL with
   `python make_demo_sql.py`.

---

## 9. Benchmarks

The benchmarks use a **separate** 3-node cluster with 1, 2 and 3 shards of
the same data. Full steps are in `bench/README.md` (on the `benchmarks`
branch). In short:

```powershell
$env:BENCH_DATA_DIR = "D:\arxiv\arxiv_embedded"
docker compose -p comp6321-bench -f bench/docker-compose.bench.yml up -d
python bench\load_bench.py
python bench\run_benchmarks.py --data D:\arxiv\arxiv_embedded --label bf16
python bench\plot_results.py
```

It needs about 7 GB of RAM per node. **Stop the main cluster first**
(`cluster.sh down`), or the laptop runs out of memory.

---

## 10. Stop and reset

| Goal | Command | Data |
|---|---|---|
| Stop the cluster | `& "C:\Program Files\Git\bin\bash.exe" ./cluster.sh down` | Kept |
| Stop only the agent container | `docker stop langgraph` | Kept |
| Delete everything and start over | `docker compose down --volumes` | **Deleted:** run section 3 again |
| Stop the benchmark cluster | `docker compose -p comp6321-bench -f bench/docker-compose.bench.yml down` | Kept |

---

## 11. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `ModuleNotFoundError: No module named 'langchain_core'` | The virtual environment is not active: `.venv\Scripts\Activate.ps1` |
| `No module named ...` with the venv active, run from the repo root | Run from inside `langgraph/` |
| `UnicodeEncodeError: 'charmap' codec ...` | `$env:PYTHONIOENCODING = "utf-8"` |
| First search takes 10+ seconds | The index is not in memory: `cluster.sh warm` |
| Connection refused on port 8123 | The cluster is not running: `cluster.sh up` |
| Can't reach Ollama | Start the Ollama app; use `127.0.0.1`, not `localhost`, in `OLLAMA_BASE_URL` |
| `model "..." not found` | `ollama pull <model>`, or fix `LLM_MODEL` in `.env` |
| The model answers without searching, or without citations | The model is too small or lacks tool support; use a larger tools-capable model or the Anthropic provider |
| Ollama runs out of memory / gets killed | Close browsers and the benchmark cluster; use a smaller model |
| A filtered search returns fewer than 10 papers | Add `vector_search_filter_strategy = 'prefilter'` (the agent and demo file 3 already do) |
| A hand-typed query reads ~500k–1M rows | Add `prefer_localhost_replica = 0`, and `ORDER BY` the raw `cosineDistance(...)` |
| `Not found column embedding` | Do not reference `embedding` in the `WHERE` of an index query |
| `cluster.sh load` fails after the 1M load | Expected: it loads rows without embeddings; use `load_embedded.py` |
| Port 2024 already in use | The `langgraph` container is running: `docker stop langgraph` before `langgraph dev` |
