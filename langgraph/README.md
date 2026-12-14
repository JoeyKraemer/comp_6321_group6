# LangGraph RAG agent

Conversational search over the arXiv papers in the ClickHouse cluster.
The agent decides when to query the database; all retrieval (vector
search, category filters, aggregation) runs as SQL on the `arxiv.papers`
Distributed table, which fans out to every shard.

Step-by-step setup and run instructions for the whole project, including
switching the LLM, are in [`../RUNNING.md`](../RUNNING.md).

```
START -> agent --(tool call?)--> tools -> agent -> ... -> END
```

| File | Purpose |
|---|---|
| `graph.py` | The LangGraph graph (agent node + tool node) and system prompt |
| `tools.py` | Tools the agent can call |
| `retrieval.py` | Query embedding and the ClickHouse SQL |
| `llm.py` | Chat model selection (Ollama or Anthropic) |
| `settings.py` | Configuration from environment variables / `.env` |
| `chat.py` | Terminal chat for testing and demos |

## Tools

| Tool | What it runs |
|---|---|
| `search_papers` | Top-k papers by `cosineDistance` to the query embedding |
| `search_papers_in_categories` | Same, with a `WHERE` filter on arXiv categories (hybrid vector + SQL) |
| `research_areas_for_topic` | Nearest 50 papers, `ARRAY JOIN` categories, `GROUP BY` category |

Each tool result ends with the rows scanned and the query time reported by ClickHouse.

## Requirements

- The cluster running with embedded papers (`cluster.sh up`, then
  `python scripts/load_embedded.py D:/arxiv/arxiv_embedded --recreate`).
- An LLM: either Ollama with a local model, or an Anthropic API key.
- Query embeddings must match the selected corpus vectors. Use `EMBEDDING_PROVIDER=sentence-transformers` for the existing MiniLM model, or `EMBEDDING_PROVIDER=ollama` for the exact Ollama embedding model used for the corpus. Set `PAPERS_TABLE`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`, and `EMBEDDING_QUERY_FORMAT` together; see [`../VM_DOCKER_TEMPLATE.md`](../VM_DOCKER_TEMPLATE.md) for MiniLM/Qwen examples.

## Configuration

Copy `.env.example` to `.env` in this folder and edit it. Main settings:

| Variable | Default | Notes |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | `ollama` or `anthropic` |
| `LLM_MODEL` | `qwen3.5:9b` / `claude-haiku-5-5` | Default depends on the provider |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama chat endpoint; also default embedding endpoint |
| `EMBEDDING_PROVIDER` | `sentence-transformers` | `sentence-transformers` or `ollama` |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | Must exactly match corpus model/tag |
| `EMBEDDING_DIM` | `384` | Must match vector dimensions stored in ClickHouse |
| `EMBEDDING_QUERY_FORMAT` | `raw` | `raw` or `qwen3-paper` |
| `PAPERS_TABLE` | `arxiv.papers` | Isolated table holding vectors for the selected model |
| `ANTHROPIC_API_KEY` | | Only for `anthropic` |
| `DEFAULT_TOP_K` | `5` | Papers per search |
| `ABSTRACT_CHARS` | `600` | Abstract length sent to the model; lower it to speed up local models |

## Running

Run from **inside this folder**. From the repository root, the `langgraph/`
folder shadows the `langgraph` Python package.

```bash
pip install -r requirements.txt
python chat.py                                  # interactive chat
python chat.py "papers about HNSW memory use"   # one question
langgraph dev                                   # API + Studio UI on port 2024
```

In Docker, `cluster.sh up` builds and starts the `langgraph` service on port 2024.
It connects to `clickhouse-1` and reads LLM settings from `langgraph/.env`.
The container reaches Ollama on the host through `host.docker.internal`. This
works as-is with Docker Desktop; with Docker on Linux, Ollama must listen on all
interfaces (set `OLLAMA_HOST=0.0.0.0` on the host and restart Ollama).

## Demo fallback: plain SQL in the Play UI

If the LLM is slow or misbehaves, the same retrieval runs as plain SQL in the
ClickHouse Play UI at `http://localhost:8123/play` (user `default`, the cluster
password). The UI shows the elapsed time and rows read for every query.

`demo_sql/` holds ready-to-paste queries:

| File | Shows |
|---|---|
| `1_semantic_search.sql` | Semantic search with the HNSW index |
| `2_exact_search.sql` | The same search as an exact scan, for comparison |
| `3_hybrid_category_filter.sql` | Vector search + category filter |
| `4_hybrid_group_by.sql` | Vector search + `GROUP BY` category |
| `5_similar_to_paper.sql` | "More like this paper", using a stored embedding |
| `6_cluster_layout.sql` | Papers per shard and replica |
| `all_demo_queries.sql` | All six in demo order: paste once, click inside a query, Ctrl+Enter |

ClickHouse has no built-in text embedding function, so files 1-4 contain
the query vector as a literal. Regenerate them for another topic with:

```bash
python make_demo_sql.py "graph neural networks" cs.LG
```

## Performance note

On a CPU-only laptop, `qwen3.5:9b` answers in about 3 to 6 minutes because it
has to read the retrieved abstracts at a few tokens per second. The database
part is fast on ClickHouse 25.8: 40-200 ms for a plain search (HNSW index),
0.5-1 s with a category or date filter (filtered rows are scanned exactly, so
the top k are always complete). For live demos use a hosted model or a GPU.
