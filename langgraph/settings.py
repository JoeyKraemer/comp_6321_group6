"""Runtime configuration, read from environment variables (or langgraph/.env)."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))


def _env(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or default


# ClickHouse: any node works as the coordinator for the Distributed table.
CLICKHOUSE_HOST = _env("CLICKHOUSE_HOST", "127.0.0.1")
CLICKHOUSE_PORT = int(_env("CLICKHOUSE_PORT", "8123"))
CLICKHOUSE_USER = _env("CLICKHOUSE_USER", "default")
CLICKHOUSE_PASSWORD = _env("CLICKHOUSE_PASSWORD", "clickhouse")
PAPERS_TABLE = _env("PAPERS_TABLE", "arxiv.papers")

# Ollama base URL is shared by chat generation and optional Ollama embeddings.
OLLAMA_BASE_URL = _env("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

# Query vectors must use the same model, formatting, normalization, dimension
# and ClickHouse table as the indexed paper vectors. Provider may be
# "sentence-transformers" (existing path) or "ollama" (matching corpus run).
EMBEDDING_PROVIDER = _env("EMBEDDING_PROVIDER", "sentence-transformers").lower()
EMBEDDING_MODEL = _env("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
EMBEDDING_DIM = int(_env("EMBEDDING_DIM", "384"))
EMBEDDING_QUERY_FORMAT = _env("EMBEDDING_QUERY_FORMAT", "raw").lower()
EMBEDDING_OLLAMA_URL = _env("EMBEDDING_OLLAMA_URL", OLLAMA_BASE_URL)

# LLM: "ollama" (local, no key) or "anthropic" (hosted, needs ANTHROPIC_API_KEY).
LLM_PROVIDER = _env("LLM_PROVIDER", "ollama").lower()
LLM_MODEL = _env(
    "LLM_MODEL",
    "claude-haiku-5-5" if LLM_PROVIDER == "anthropic" else "qwen3.5:9b",
)
# Reasoning mode makes local models much slower on a CPU and is not needed here.
LLM_THINKING = _env("LLM_THINKING", "false").lower() in ("1", "true", "yes")
ANTHROPIC_EFFORT = _env("ANTHROPIC_EFFORT", "low")

# Retrieval defaults.
DEFAULT_TOP_K = int(_env("DEFAULT_TOP_K", "5"))
ABSTRACT_CHARS = int(_env("ABSTRACT_CHARS", "600"))
