"""Vector retrieval over the distributed arXiv table.

The query text is embedded here with the same model used for the papers;
the nearest-neighbour search, filtering and aggregation all run inside
ClickHouse against the Distributed table, which fans out to every shard
and merges the per-shard top-k on the coordinator node.
"""

import math
from dataclasses import dataclass
from functools import lru_cache

import clickhouse_connect
import requests

import settings


@dataclass
class Paper:
    arxiv_id: str
    published: str
    title: str
    abstract: str
    categories: list[str]
    distance: float


@dataclass
class QueryStats:
    elapsed_ms: float
    rows_read: int


@lru_cache(maxsize=1)
def _embedder():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(settings.EMBEDDING_MODEL)


def _format_query(text: str) -> str:
    """Apply the query-side template paired with a corpus embedding model."""
    if settings.EMBEDDING_QUERY_FORMAT == "raw":
        return text
    if settings.EMBEDDING_QUERY_FORMAT == "qwen3-paper":
        task = "Given a research paper title and abstract, retrieve semantically relevant research papers."
        return f"Instruct: {task}\nQuery: {text}"
    raise ValueError(f"Unknown EMBEDDING_QUERY_FORMAT: {settings.EMBEDDING_QUERY_FORMAT}")


def embed(text: str) -> list[float]:
    query = _format_query(text)
    if settings.EMBEDDING_PROVIDER == "sentence-transformers":
        vector = _embedder().encode(query, normalize_embeddings=True).tolist()
    elif settings.EMBEDDING_PROVIDER == "ollama":
        response = requests.post(
            f"{settings.EMBEDDING_OLLAMA_URL.rstrip('/')}/api/embed",
            json={"model": settings.EMBEDDING_MODEL, "input": query,
                  "options": {"num_ctx": 8192}},
            timeout=120,
        )
        response.raise_for_status()
        vectors = response.json().get("embeddings", [])
        if len(vectors) != 1:
            raise ValueError(f"Expected one query embedding, got {len(vectors)}")
        vector = [float(value) for value in vectors[0]]
        norm = math.sqrt(sum(value * value for value in vector))
        if not all(math.isfinite(value) for value in vector) or not math.isfinite(norm) or norm == 0:
            raise ValueError("Embedding response contains invalid values or a zero vector")
        vector = [value / norm for value in vector]
    else:
        raise ValueError(f"Unknown EMBEDDING_PROVIDER: {settings.EMBEDDING_PROVIDER}")

    if len(vector) != settings.EMBEDDING_DIM:
        raise ValueError(
            f"Embedding has {len(vector)} dimensions, expected {settings.EMBEDDING_DIM}; "
            "check that the query model matches the indexed corpus"
        )
    return vector


def _client():
    return clickhouse_connect.get_client(
        host=settings.CLICKHOUSE_HOST,
        port=settings.CLICKHOUSE_PORT,
        username=settings.CLICKHOUSE_USER,
        password=settings.CLICKHOUSE_PASSWORD,
    )


def _stats(result) -> QueryStats:
    summary = getattr(result, "summary", None) or {}
    return QueryStats(
        elapsed_ms=int(summary.get("elapsed_ns", 0)) / 1e6,
        rows_read=int(summary.get("read_rows", 0)),
    )


# Query every shard over the network. On ClickHouse 25.3 the coordinator's own
# shard otherwise skips the HNSW vector index (sql/vector_index.sql).
_QUERY_SETTINGS = {"prefer_localhost_replica": 0}

# Filtered searches (category, date) on 25.8: apply the WHERE first, then scan
# the matching rows exactly. The default lets the index pick the nearest rows
# first and filters afterwards, which returns fewer than k papers when the
# filter is selective (measured: 3 of 10 for q-bio since 2026-06).
_FILTERED_SETTINGS = {"vector_search_filter_strategy": "prefilter"}


@lru_cache(maxsize=1)
def _server_supports_filter_strategy() -> bool:
    """25.8 has vector_search_filter_strategy; 25.3 rejects unknown settings."""
    client = _client()
    try:
        return bool(client.query(
            "SELECT count() FROM system.settings WHERE name = 'vector_search_filter_strategy'"
        ).result_rows[0][0])
    finally:
        client.close()

# Category prefixes: "cs" matches every cs.* category, "cs.DB" matches cs.DB.
_CATEGORY_FILTER = (
    "arrayExists(c -> arrayExists(p -> startsWith(c, p), {cats:Array(String)}), categories)"
)


def search(query: str, k: int, categories: list[str] | None = None,
           published_after: str | None = None):
    """Top-k papers by cosine distance, optionally filtered by category and date.

    Without filters the query has the plain `ORDER BY distance LIMIT k`
    shape that the HNSW index serves. With a filter, the matching rows are
    scanned exactly (pre-filtering), so the top k are always complete.
    """
    params = {"q": embed(query), "k": k}
    conditions = []
    if categories:
        conditions.append(_CATEGORY_FILTER)
        params["cats"] = categories
    if published_after:
        conditions.append("published >= {since:Date}")
        params["since"] = published_after
    # No notEmpty(embedding) here: on 25.8 the index path drops the embedding
    # column (it reads a precomputed _distance), so referring to it fails.
    # The loader only inserts rows that have embeddings.
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    sql = f"""
        SELECT arxiv_id, toString(published), title, abstract, categories,
               cosineDistance(embedding, {{q:Array(Float32)}}) AS dist
        FROM {settings.PAPERS_TABLE}
        {where}
        ORDER BY dist ASC
        LIMIT {{k:UInt32}}
    """
    client = _client()
    try:
        query_settings = dict(_QUERY_SETTINGS)
        if conditions and _server_supports_filter_strategy():
            query_settings.update(_FILTERED_SETTINGS)
        result = client.query(sql, parameters=params, settings=query_settings)
    finally:
        client.close()

    papers = [
        Paper(arxiv_id=i, published=p, title=t, abstract=a, categories=list(c), distance=float(d))
        for i, p, t, a, c, d in result.result_rows
    ]
    return papers, _stats(result)


def category_overview(query: str, pool: int, top_n: int):
    """Which categories hold the papers closest to the query.

    Takes the `pool` nearest papers, expands their category arrays and
    aggregates per category: number of matching papers, best distance and
    the title of the closest paper.
    """
    sql = f"""
        SELECT cat,
               count() AS papers,
               min(dist) AS best_dist,
               argMin(title, dist) AS closest_title
        FROM (
            SELECT title, categories,
                   cosineDistance(embedding, {{q:Array(Float32)}}) AS dist
            FROM {settings.PAPERS_TABLE}
            ORDER BY dist ASC
            LIMIT {{pool:UInt32}}
        )
        ARRAY JOIN categories AS cat
        GROUP BY cat
        ORDER BY papers DESC, best_dist ASC
        LIMIT {{n:UInt32}}
    """
    client = _client()
    try:
        result = client.query(
            sql,
            parameters={"q": embed(query), "pool": pool, "n": top_n},
            settings=_QUERY_SETTINGS,
        )
    finally:
        client.close()

    rows = [
        (cat, int(n), float(best), title) for cat, n, best, title in result.result_rows
    ]
    return rows, _stats(result)
