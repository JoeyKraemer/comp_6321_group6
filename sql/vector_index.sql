-- HNSW vector similarity index on every shard's local table.
--
-- Run AFTER every row has its 384-dim embedding: once the index exists,
-- ClickHouse rejects inserts with empty embedding arrays.
--
-- The index lives on arxiv.papers_local (one HNSW graph per data part, on
-- each replica). Queries against the arxiv.papers Distributed table fan out,
-- each shard searches its own index, and the coordinator merges the per-shard
-- top-k results.
--
-- ClickHouse 25.8 syntax (the cluster's version): vector_similarity('hnsw',
-- distance, dimensions, quantization, hnsw_max_connections_per_layer,
-- hnsw_candidate_list_size_for_construction).
-- On 25.3 leave out the dimension: ('hnsw', 'cosineDistance', 'bf16', 32, 128).
-- Quantization: 'f32', 'f16', 'bf16' or 'i8'.
-- For the full dataset, scripts/load_embedded.py builds the index for you.

SET allow_experimental_vector_similarity_index = 1;

ALTER TABLE arxiv.papers_local ON CLUSTER comp6321_cluster
    ADD INDEX IF NOT EXISTS vec_idx embedding
    TYPE vector_similarity('hnsw', 'cosineDistance', 384, 'bf16', 32, 128)
    GRANULARITY 100000000;

-- Build the index for data inserted before the index existed.
ALTER TABLE arxiv.papers_local ON CLUSTER comp6321_cluster
    MATERIALIZE INDEX vec_idx
    SETTINGS mutations_sync = 2;
