"""Write ready-to-paste SQL for the ClickHouse Play UI (http://localhost:8123/play).

This is the demo fallback that needs no LLM: the same retrieval the agent's
tools run, as plain SQL. ClickHouse (25.3 and 25.8) has no built-in text embedding
function, so the query text is embedded here and written into the SQL as a
literal vector (a literal is also what the HNSW index needs).

Run from inside the langgraph/ folder:
    python make_demo_sql.py                                   # default demo questions
    python make_demo_sql.py "graph neural networks" cs.LG    # your own topic + category

Files are written to demo_sql/.
"""

import sys
from pathlib import Path

from retrieval import embed

OUT = Path(__file__).with_name("demo_sql")

DEFAULT_TOPIC = "memory efficient vector similarity search indexes"
DEFAULT_CATEGORY = "cs.DB"
DEFAULT_AREAS_TOPIC = "reinforcement learning for robots"
SINCE = "2025-01-01"


def vector_literal(text: str) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in embed(text)) + "]"


def semantic(topic: str) -> str:
    return f"""-- 1. Semantic search with the HNSW index (fan-out to every shard, top-k merged)
-- Topic: {topic}
WITH {vector_literal(topic)} AS q
SELECT arxiv_id, published, title, arrayStringConcat(categories, ' ') AS category_list,
       round(cosineDistance(embedding, q), 3) AS dist
FROM arxiv.papers
ORDER BY cosineDistance(embedding, q) ASC  -- unrounded: the HNSW index matches this exact expression
LIMIT 10
SETTINGS prefer_localhost_replica = 0;
"""


def exact(topic: str) -> str:
    return f"""-- 2. The same search as an exact full scan (vector index switched off).
-- Compare the result and the elapsed time / rows read with file 1.
-- Topic: {topic}
WITH {vector_literal(topic)} AS q
SELECT arxiv_id, published, title, arrayStringConcat(categories, ' ') AS category_list,
       round(cosineDistance(embedding, q), 3) AS dist
FROM arxiv.papers
ORDER BY cosineDistance(embedding, q) ASC  -- unrounded: the HNSW index matches this exact expression
LIMIT 10
SETTINGS prefer_localhost_replica = 0, query_plan_try_use_vector_search = 0;
"""


def hybrid_filter(topic: str, category: str) -> str:
    return f"""-- 3. Hybrid query: vector similarity + SQL filters on category and date
-- Topic: {topic} | category prefix: {category} | published from {SINCE}
WITH {vector_literal(topic)} AS q
SELECT arxiv_id, published, title, arrayStringConcat(categories, ' ') AS category_list,
       round(cosineDistance(embedding, q), 3) AS dist
FROM arxiv.papers
WHERE arrayExists(c -> startsWith(c, '{category}'), categories)
  AND published >= '{SINCE}'
ORDER BY cosineDistance(embedding, q) ASC  -- unrounded: the HNSW index matches this exact expression
LIMIT 10
-- prefilter: apply the WHERE first, then rank the matching rows exactly, so all
-- 10 results are returned even when the filter is selective.
SETTINGS prefer_localhost_replica = 0, vector_search_filter_strategy = 'prefilter';
"""


def hybrid_groupby(topic: str) -> str:
    return f"""-- 4. Hybrid query: vector search + distributed aggregation
-- Which categories hold the 50 papers closest to the topic?
-- Topic: {topic}
WITH {vector_literal(topic)} AS q
SELECT cat,
       count() AS papers,
       round(min(dist), 3) AS best_dist,
       argMin(title, dist) AS closest_paper
FROM (
    SELECT title, categories, cosineDistance(embedding, q) AS dist
    FROM arxiv.papers
    ORDER BY dist ASC
    LIMIT 50
)
ARRAY JOIN categories AS cat
GROUP BY cat
ORDER BY papers DESC, best_dist ASC
LIMIT 10
SETTINGS prefer_localhost_replica = 0;
"""


SIMILAR_TO_PAPER = """-- 5. "More like this paper": uses a stored paper's embedding, no Python needed.
-- Change the arXiv ID to any paper in the table (2312.00752 is the Mamba paper).
WITH (
    SELECT embedding FROM arxiv.papers
    WHERE arxiv_id = '2312.00752'
    LIMIT 1
) AS q
SELECT arxiv_id, published, title, arrayStringConcat(categories, ' ') AS category_list,
       round(cosineDistance(embedding, q), 3) AS dist
FROM arxiv.papers
ORDER BY cosineDistance(embedding, q) ASC  -- unrounded: the HNSW index matches this exact expression
LIMIT 10;
"""

CLUSTER_LAYOUT = """-- 6. How the papers are spread over shards and replicas
SELECT getMacro('shard') AS shard,
       getMacro('replica') AS replica,
       count() AS papers,
       countIf(length(embedding) = 384) AS with_embedding
FROM clusterAllReplicas('comp6321_cluster', arxiv.papers_local)
GROUP BY shard, replica
ORDER BY shard, replica;
"""


def main() -> None:
    topic = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_TOPIC
    category = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_CATEGORY
    areas_topic = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_AREAS_TOPIC

    OUT.mkdir(exist_ok=True)
    files = {
        "1_semantic_search.sql": semantic(topic),
        "2_exact_search.sql": exact(topic),
        "3_hybrid_category_filter.sql": hybrid_filter(topic, category),
        "4_hybrid_group_by.sql": hybrid_groupby(areas_topic),
        "5_similar_to_paper.sql": SIMILAR_TO_PAPER,
        "6_cluster_layout.sql": CLUSTER_LAYOUT,
    }
    for name, sql in files.items():
        (OUT / name).write_text(sql, encoding="utf-8", newline="\n")
        print(f"wrote {OUT.name}/{name}")

    # All six in one file, in demo order (cluster layout first). Paste it into
    # the Play UI once; it runs the query the cursor is in (Ctrl+Enter).
    demo_order = ["6_cluster_layout.sql", "1_semantic_search.sql", "2_exact_search.sql",
                  "3_hybrid_category_filter.sql", "4_hybrid_group_by.sql",
                  "5_similar_to_paper.sql"]
    header = (
        "-- All demo queries, in demo order. Paste this whole file into the Play UI\n"
        "-- (http://localhost:8123/play, user default), click inside ONE query and\n"
        "-- press Ctrl+Enter: the Play UI runs only the query under the cursor.\n"
        "-- Compare elapsed time and rows read of queries 1 and 2 (index vs exact scan).\n"
        f"-- Generated by make_demo_sql.py; topic: {topic}\n"
    )
    divider = "\n-- " + "=" * 72 + "\n\n"
    combined = header + divider + divider.join(files[n].strip() + "\n" for n in demo_order)
    (OUT / "all_demo_queries.sql").write_text(combined, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.name}/all_demo_queries.sql")


if __name__ == "__main__":
    main()
