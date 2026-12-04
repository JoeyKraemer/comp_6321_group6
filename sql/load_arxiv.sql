-- Loads the raw arXiv JSON sample without embeddings (filled in later by
-- scripts/generate_embeddings.py). Build the HNSW index only after every row
-- has an embedding: ClickHouse rejects empty vectors once it exists.
-- For the full pre-embedded dataset use scripts/load_embedded.py instead.
INSERT INTO arxiv.papers (id, arxiv_id, title, abstract, categories, published, embedding)
SELECT
    cityHash64(arxiv_id) AS id,
    JSONExtractString(json, 'id') AS arxiv_id,
    JSONExtractString(json, 'title') AS title,
    JSONExtractString(json, 'abstract') AS abstract,
    arrayFilter(c -> c != '', splitByChar(' ', trimBoth(JSONExtractString(json, 'categories')))) AS categories,
    -- Kaggle snapshot: versions[1].created ("Mon, 2 Apr 2007 19:18:42 GMT");
    -- trimmed samples may only carry published or update_date.
    toDate(parseDateTimeBestEffortOrZero(multiIf(
        JSONHas(json, 'versions'), JSONExtractString(json, 'versions', 1, 'created'),
        JSONHas(json, 'published'), JSONExtractString(json, 'published'),
        JSONExtractString(json, 'update_date')))) AS published,
    CAST([], 'Array(Float32)') AS embedding
FROM file('arxiv-metadata-oai-snapshot.json', 'JSONAsString');
