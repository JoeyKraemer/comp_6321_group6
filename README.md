# Distributed Vector Search in ClickHouse

A Concordia COMP 6321 group project exploring ClickHouse as a distributed embeddings store for semantic search. The planned system combines a sharded ClickHouse cluster, approximate nearest-neighbor (ANN) search, and a LangGraph conversational RAG layer over a public arXiv dataset.

## The idea behind the project

Universities and research institutes produce a steady stream of reports, theses and articles, and many of them want to archive that material and keep it findable for the long term. Keyword search over such an archive works only when the reader already knows the right words. Semantic search finds papers by meaning, and a conversational layer can answer questions with cited sources.

The idea was to build a system that is not tied to one collection: any dataset of academic documents can be embedded, stored and searched. A sharded and replicated ClickHouse cluster holds the vectors next to the metadata, so the archive can grow by adding nodes and keeps answering when a node fails. A LangGraph agent sits on top so people can ask questions in plain language and get answers that point back to the original documents.

The public arXiv dataset is the demo corpus, chosen because it is large (1.5M papers here) and open. Moving to another archive means swapping the data and its embeddings, not redesigning the system. The project tests whether this design holds up: how embedding models compare on such a corpus, how the cluster behaves when a worker dies, and how well an agent can retrieve and cite from it.

## Project goals

- Compare exact vector search with HNSW-based ANN search, including latency and recall@k.
- Use four ClickHouse nodes as two shards with two replicas per shard for node-level data failover.
- Explore hybrid vector search with SQL filters and aggregations.
- Build a LangGraph application that presents retrieved papers with an LLM-generated answer and sources.
- Evaluate quantization and, as the cluster supports it, replication and node-failure behavior.
- Compare two embedding models (MiniLM, 384 dims, and Qwen3-Embedding 0.6B, 1024 dims) on a 1.5M-paper corpus.
- Kill a worker VM and show that the system keeps answering with identical results.
- Compare three chat models in the LangGraph agent, and predetermined SQL tools (Mode A) against model-written read-only SQL (Mode B; not built yet), scored on a 100-question set.

The project proposal is in [`distributed-vector-search-in-clickhouse-course-project-proposal.md`](distributed-vector-search-in-clickhouse-course-project-proposal.md). **To run everything** (setup, loading the 1M embedded papers, the agent, the demo, switching the LLM, making more embeddings), follow [`RUNNING.md`](RUNNING.md). Project status and results are in [`HANDOFF.md`](HANDOFF.md).

## Local development stack

Docker Compose starts four ClickHouse nodes, a ClickHouse Keeper instance, and a minimal LangGraph API service. ClickHouse is configured as two shards with two replicas per shard. Tables using `ReplicatedMergeTree` can keep each shard available if one of its ClickHouse nodes fails. This is node-level data failover, not high availability for host, disk, or Keeper failures.

| Service | Host port | Purpose |
|---|---:|---|
| ClickHouse node 1 | `8123` (HTTP), `9000` (native) | Shard 1, replica 1 |
| ClickHouse node 2 | `8124` (HTTP), `9001` (native) | Shard 1, replica 2 |
| ClickHouse node 3 | `8125` (HTTP), `9002` (native) | Shard 2, replica 1 |
| ClickHouse node 4 | `8126` (HTTP), `9003` (native) | Shard 2, replica 2 |
| ClickHouse Keeper | `9181` | Coordination |
| LangGraph API | `2024` | Agent API and development UI |

## Course demo deployment: five VMs plus local AI host

The failover demo runs on five Fedora Server 45 VMs under libvirt, each running Docker. Ollama and LangGraph run as containers on the Fedora host.

| VM | Address | Role |
|---|---|---|
| `ch-worker-1` | `192.168.122.19` | shard 01, replica 1 |
| `ch-worker-2` | `192.168.122.130` | shard 01, replica 2 |
| `ch-worker-3` | `192.168.122.220` | shard 02, replica 1 |
| `ch-worker-4` | `192.168.122.184` | shard 02, replica 2 |
| `ch-keeper` | `192.168.122.150` | ClickHouse Keeper plus a data-less ClickHouse coordinator |

- **Entry point:** LangGraph and the loader query through the coordinator on the keeper VM, so stopping any worker leaves the entry point alive. Stopping one worker VM keeps queries working because its partner replica serves that shard.
- **Limits:** all VMs share one physical host and Keeper is a single VM, so this shows worker-VM failover only, not host or Keeper high availability.
- **Networking:** the VM containers use `network_mode: host`. ClickHouse `ON CLUSTER` DDL does not run behind Docker's bridge network, because a node must see the cluster's IP as its own. The VMs' firewalld must allow TCP 8123, 9000 and 9009 (and 9181 and 9234 on the keeper VM).
- **Embeddings:** the 1.5M-paper corpus exists for MiniLM (384 dims) and Qwen3-Embedding (1024 dims). Each model loads into its own database (`arxiv_minilm`, `arxiv_qwen3`) with `scripts/load_embedded.py`.
- **Experiments and results:** [`experiments/README.md`](experiments/README.md) is the evaluation report guide (scripts, raw data, figures, limits). Combined results of three repeated runs (mean ± sd, with AI-authored takeaways clearly labelled) are in [`experiments/results/aggregate/AGGREGATE.md`](experiments/results/aggregate/AGGREGATE.md); per-run data and plots sit in `experiments/results/run1..run3/`. [`experiments/MANUAL_STEPS.md`](experiments/MANUAL_STEPS.md) lists every step as plain commands.
- **Evaluation:** `eval/questions.md` holds 100 draft questions (40 dev, 60 test) for the Qwen vs MiniLM and agent comparisons; the plan is in [`EXPERIMENT_PLAN.md`](EXPERIMENT_PLAN.md).
- **Status:** both embedding tables are loaded (1.5M papers each) with HNSW indexes. The failover test (below) and an end-to-end agent run have passed. Mode B SQL, the eval labels and the 100-question run are still open.
- **Compose files:** [`docker/`](docker/README.md) holds the per-VM Compose projects, `scripts/vm-docker.sh` starts and stops them over SSH, and [`VM_DOCKER_TEMPLATE.md`](VM_DOCKER_TEMPLATE.md) has the full setup guide.

### Run the VM demo

1. Start the VMs (`virsh start ch-keeper ch-worker1 ... ch-worker4`), then start each stack: `sshpass -e scripts/vm-docker.sh start <keeper|worker-1..4>` (run per target; `SSHPASS` holds the VM root password). Per-VM settings live in `docker/environmentals/*.env` (demo values only); push them with `sync-env`.
2. Load an embedding model into its own database through the coordinator, for example Qwen3:
   ```bash
   CLICKHOUSE_HOST=192.168.122.150 CLICKHOUSE_QUERY_NODE=192.168.122.150 \
   CLICKHOUSE_ALL_NODES=... CLICKHOUSE_SHARD_PORTS=... CLICKHOUSE_PASSWORD=... \
   python scripts/load_embedded.py <parquet-folder> --database arxiv_qwen3 --dimension 1024 --recreate
   ```
   See `VM_DOCKER_TEMPLATE.md` §10 for the full variable values (MiniLM uses `arxiv_minilm`, 384 dims).
3. On the host, copy `docker/compose/.env.example` to `docker/compose/.env`, pick the embedding arm (`EMBEDDING_*`, `PAPERS_TABLE`; both arms are listed in `VM_DOCKER_TEMPLATE.md`), then `cd docker/compose && docker compose up -d --no-deps --build langgraph`. If a GPU Ollama container named `comp6321-ollama` is already running, reuse it; otherwise start the compose `ollama` service. Pull a chat model, for example `ollama pull qwen3.5:9b`. LangGraph runs with host networking and listens on `http://127.0.0.1:2024`.
4. Ask a question: `docker exec comp6321-langgraph python chat.py "your question"`.
5. Shut down: stop the host containers, then `virsh shutdown` each VM.

### Measured so far

- **Failover:** with the 1.5M-paper data loaded, shutting down one worker VM returned identical query results from the partner replica and the worker recovered in about 15 s after restart. This was a graceful shutdown, read-only; a hard power cut, the write path and two simultaneous worker losses are untested.
- **Agent:** one question with `qwen3.5:9b` on the Radeon 890M took about 40 s end to end (query embedding plus search about 0.1 s). The answer showed a citation-numbering mismatch that the evaluation should score.
- **Recall:** recall@10 of HNSW against exact search was checked on only 10 queries, so treat it as a smoke test.

The root `docker-compose.yml` below is the earlier single-host development setup; it is not used for the VM deployment.

## Requirements

- Docker Engine and Docker Compose v2
- Dataset: [`Cornell-University/arxiv`](https://www.kaggle.com/datasets/Cornell-University/arxiv)

## Start and manage the cluster

Use `cluster.sh` to start the full stack, wait for all four ClickHouse nodes, and apply the replicated schema:

```bash
./cluster.sh up
```

The local ClickHouse credentials default to user `default` and password `clickhouse`. This default is for local development only. Override it when starting the stack:

```bash
CLICKHOUSE_PASSWORD='your-local-password' ./cluster.sh up
```

Other commands:

```bash
./cluster.sh status
./cluster.sh init
./cluster.sh warm    # load the HNSW index into memory on every replica (run after restarts)
./cluster.sh down
```

`init` reapplies the idempotent SQL schema. `load` imports `data/arxiv-metadata-oai-snapshot.json` through the distributed table. `down` stops the stack but keeps named volume data; `docker compose down --volumes` removes the data too.

The LangGraph API runs at `http://localhost:2024` (open it in LangGraph Studio). The agent searches the `arxiv.papers` table; see `langgraph/README.md`. ClickHouse nodes are configured with the `comp6321_cluster` cluster name; for example, from the first node:

```bash
docker compose exec clickhouse-1 clickhouse-client \
  --user default --password clickhouse \
  --query "SELECT hostName(), version() FROM clusterAllReplicas('comp6321_cluster', system.one)"
```

Stop the stack with `docker compose down`. Persistent database data remains in named Docker volumes; remove it with `docker compose down --volumes` when you want a clean reset.

## Apply SQL setup scripts

Shared schema and initialization queries live in tracked `.sql` files. Apply the replicated papers-table schema to the cluster with:

```bash
docker compose exec -T clickhouse-1 clickhouse-client \
  --user default --password clickhouse < sql/init.sql
```

Use the same `CLICKHOUSE_PASSWORD` value configured when the stack was started if you override the local default. The `arxiv.papers` Distributed table routes inserts by `cityHash64(id)` to one of two shards. Each shard has two `ReplicatedMergeTree` copies coordinated by Keeper.

The repository expects the arXiv metadata JSONL snapshot at `data/arxiv-metadata-oai-snapshot.json`. Each line is a JSON object. Load it after starting the cluster with:

```bash
./cluster.sh load
```

`sql/load_arxiv.sql` hashes arXiv's string IDs into `UInt64`, splits the whitespace-separated `categories` string into an array, and loads title and abstract. The snapshot does not contain embeddings, so `embedding` is initially empty; generate and populate vectors before running semantic vector search. The dataset is about 5.7 GB, is git-ignored, and is bind-mounted under ClickHouse's `user_files` directory. Loading reads the complete file and may take a while. `./cluster.sh load` appends rows, so avoid rerunning it unless you intend to insert the dataset again.

Run the automated failover test with `./cluster.sh test-failover`. It creates isolated temporary tables and test rows, verifies that one replica outage returns identical results, verifies that taking down both replicas of a shard makes the distributed query fail while the other shard remains queryable, then restarts the stopped nodes and checks recovery. It removes the test tables afterward. Avoid running it while other people are using this Compose cluster because it stops `clickhouse-1` and `clickhouse-2` briefly.

This Compose setup uses a single Keeper instance, so it is a development demonstration of ClickHouse node failover, not resilient coordination or production high availability.

## Search workflow

1. Embed the papers: 1M on a Kaggle GPU (`embeddings/`, about 50 minutes), the 1.5M MiniLM/Qwen3 sets with `embeddings/ollama_ab_experiment.py`, or the small JSON sample in the cluster with `scripts/generate_embeddings.py`.
2. Load the embedded Parquet files and build the HNSW index: `python scripts/load_embedded.py <folder> --recreate`. Add `--database` and `--dimension` for a per-model database (see the VM demo section).
3. Compare exact scans with HNSW queries on 1, 2 and 3 shards (`bench/`).
4. Ask the LangGraph agent, which cites papers with arXiv IDs (`langgraph/`).
5. Fault-tolerance experiments: `./cluster.sh test-failover` (local Compose) or shutting down a worker VM (VM demo).
6. Score the agent and the two embedding models on `eval/questions.md` once the labels are filled in.

The cluster runs ClickHouse 25.8. 25.3 has no vector-index cache, so HNSW queries were slower than exact scans there. See `HANDOFF.md` for status, results and known issues.

See the proposal for the architecture, experiment plan, team areas, timeline, and references.

## Generative AI Acknowledgement 

Generative AI was used in every aspect of this project. Please see the folder named "ai_chats" which includes AI chat history and conversations
as well as prompts used by the team when building this project.
