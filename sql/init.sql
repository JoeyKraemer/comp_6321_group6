CREATE DATABASE IF NOT EXISTS arxiv ON CLUSTER comp6321_cluster;

-- id is derived from the arXiv identifier, so the shard key stays a number
-- while the identifier itself (e.g. 2401.01234) is kept for links.
-- published is the date of the paper's first arXiv version;
-- updated_at is when the row was loaded into the cluster.
CREATE TABLE IF NOT EXISTS arxiv.papers_local ON CLUSTER comp6321_cluster
(
    id UInt64 DEFAULT cityHash64(arxiv_id),
    arxiv_id String,
    title String,
    abstract String,
    categories Array(String),
    published Date,
    embedding Array(Float32),
    updated_at DateTime DEFAULT now()
)
ENGINE = ReplicatedMergeTree(
    '/clickhouse/tables/{shard}/arxiv/papers_local',
    '{replica}'
)
ORDER BY id;

CREATE TABLE IF NOT EXISTS arxiv.papers ON CLUSTER comp6321_cluster
AS arxiv.papers_local
ENGINE = Distributed(
    comp6321_cluster,
    arxiv,
    papers_local,
    cityHash64(id)
);
