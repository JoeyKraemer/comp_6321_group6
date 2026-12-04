-- 5. "More like this paper": uses a stored paper's embedding, no Python needed.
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
