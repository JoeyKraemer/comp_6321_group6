"""Tools the agent can call. Each one runs a single SQL query on the cluster."""

from datetime import date

from langchain_core.tools import tool

import retrieval
import settings


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def _format_papers(papers, stats) -> str:
    if not papers:
        return "No matching papers found."
    lines = []
    for i, p in enumerate(papers, 1):
        lines.append(
            f"[{i}] {p.title}\n"
            f"    arXiv:{p.arxiv_id} | published {p.published} | "
            f"categories: {', '.join(p.categories)} | distance: {p.distance:.3f}\n"
            f"    abstract: {_clip(p.abstract, settings.ABSTRACT_CHARS)}"
        )
    lines.append(
        f"(ClickHouse scanned {stats.rows_read} rows across all shards in {stats.elapsed_ms:.0f} ms)"
    )
    return "\n".join(lines)


@tool
def search_papers(query: str, k: int = settings.DEFAULT_TOP_K) -> str:
    """Semantic search over arXiv papers.

    Use this for any question about research papers or topics. Pass a short
    description of the topic as `query` (not the user's whole message).
    Returns the k most similar papers with title, categories, cosine
    distance (lower is more similar) and a shortened abstract.
    """
    k = max(1, min(int(k), 20))
    papers, stats = retrieval.search(query, k)
    return _format_papers(papers, stats)


@tool
def search_papers_in_categories(
    query: str,
    categories: list[str] | None = None,
    published_after: str | None = None,
    k: int = settings.DEFAULT_TOP_K,
) -> str:
    """Semantic search with SQL filters on category and/or date (hybrid vector + SQL).

    Use this when the user names a field or a time range.
    categories: e.g. databases -> ["cs.DB"], distributed computing -> ["cs.DC"],
    machine learning -> ["cs.LG", "stat.ML"], NLP -> ["cs.CL"],
    computer vision -> ["cs.CV"], robotics -> ["cs.RO"].
    A prefix such as "cs" matches every cs.* category.
    published_after: a date as YYYY-MM-DD, e.g. "2025-01-01" for papers from 2025 on.
    """
    k = max(1, min(int(k), 20))
    cleaned = [c.strip() for c in (categories or []) if c and c.strip()]
    since = (published_after or "").strip() or None
    if since:
        try:
            since = date.fromisoformat(since[:10]).isoformat()
        except ValueError:
            return f"published_after must be a date like 2025-01-01, got {published_after!r}."
    papers, stats = retrieval.search(query, k, cleaned or None, since)
    return _format_papers(papers, stats)


@tool
def research_areas_for_topic(query: str, top_n: int = 5) -> str:
    """Which arXiv categories are most active for a topic (vector search + GROUP BY).

    Use this for questions like "which fields work on X" or "where is X
    being researched". Looks at the 50 papers closest to the topic and
    counts them per category.
    """
    top_n = max(1, min(int(top_n), 15))
    rows, stats = retrieval.category_overview(query, pool=50, top_n=top_n)
    if not rows:
        return "No matching papers found."
    lines = ["Among the 50 papers closest to the topic:"]
    for cat, n, best, title in rows:
        lines.append(f"- {cat}: {n} papers (closest: \"{title}\", distance {best:.3f})")
    lines.append(
        f"(ClickHouse scanned {stats.rows_read} rows across all shards in {stats.elapsed_ms:.0f} ms)"
    )
    return "\n".join(lines)


TOOLS = [search_papers, search_papers_in_categories, research_areas_for_topic]
