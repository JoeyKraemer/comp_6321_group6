-- Shard-pruning experiment (MiniLM only): a second copy of arxiv_minilm.papers that is
-- sharded by primary category instead of by id.
--
-- Why: arxiv_minilm.papers is sharded by cityHash64(id), so a category filter can never
-- skip a shard. Here the sharding key IS the filter column, so
--   WHERE primary_category = 'cs.LG' SETTINGS optimize_skip_unused_shards = 1
-- is sent to one shard only. The existing tables are not touched.
--
-- experiments/build_papers_by_cat.py runs all of this; the statements are here for reference.
--   1. CREATE tables (no vector index yet: inserting into an indexed table is slower)
--   2. INSERT ... SELECT from arxiv_minilm.papers, in chunks
--   3. ADD INDEX + MATERIALIZE INDEX (same parameters as the baseline: hnsw, bf16, 32, 128)

CREATE TABLE IF NOT EXISTS arxiv_minilm.papers_by_cat_local ON CLUSTER comp6321_cluster
(
    id UInt64,
    arxiv_id String,
    title String,
    abstract String,
    categories Array(String),
    primary_category String,          -- categories[1]; single-valued so it can be a shard key
    published Date,
    embedding Array(Float32),
    updated_at DateTime
)
ENGINE = ReplicatedMergeTree(
    '/clickhouse/tables/{shard}/arxiv_minilm/papers_by_cat_local',
    '{replica}'
)
ORDER BY id;

CREATE TABLE IF NOT EXISTS arxiv_minilm.papers_by_cat ON CLUSTER comp6321_cluster
AS arxiv_minilm.papers_by_cat_local
ENGINE = Distributed(
    comp6321_cluster,
    arxiv_minilm,
    papers_by_cat_local,
    cityHash64(primary_category)
);

-- Copy, one chunk shown (the script loops n = 0..15 so progress is visible and a failure
-- only repeats one chunk):
--
-- INSERT INTO arxiv_minilm.papers_by_cat
-- SELECT id, arxiv_id, title, abstract, categories, arrayElement(categories, 1),
--        published, embedding, updated_at
-- FROM arxiv_minilm.papers
-- WHERE id % 16 = 0
-- SETTINGS distributed_foreground_insert = 1;

-- Index, after the copy:
--
-- SET allow_experimental_vector_similarity_index = 1;
-- ALTER TABLE arxiv_minilm.papers_by_cat_local ON CLUSTER comp6321_cluster
--     ADD INDEX IF NOT EXISTS vec_idx embedding
--     TYPE vector_similarity('hnsw', 'cosineDistance', 384, 'bf16', 32, 128)
--     GRANULARITY 100000000;
-- ALTER TABLE arxiv_minilm.papers_by_cat_local ON CLUSTER comp6321_cluster
--     MATERIALIZE INDEX vec_idx SETTINGS mutations_sync = 2;
