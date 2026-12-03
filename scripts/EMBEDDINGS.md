# Embedding Generation

## Overview

This script generates semantic embeddings for arXiv
papers stored in the distributed ClickHouse cluster.

- Model: all-MiniLM-L6-v2
- Embedding dimensions: 384
- Input: paper title and abstract
- Batch size: 64
- Normalization: L2 normalization
- Storage type: Array(Float32)

The script processes one node per shard and updates
existing records. Replicated mutations propagate the
updates to the other replicas. Papers with existing
embeddings are skipped to avoid unnecessary processing.

## Setup

From the repository root:

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r scripts/requirements-embeddings.txt

## Prepare and load a sample dataset

Download the Cornell arXiv metadata dataset from Kaggle.

    mkdir -p data
    head -n 1000 /path/to/arxiv-metadata-oai-snapshot.json > data/arxiv-metadata-oai-snapshot.json

Start the cluster and load the sample:

    bash cluster.sh up
    bash cluster.sh load

Only load the dataset once into an empty table to
avoid duplicate records.

## Generate embeddings

    python scripts/generate_embeddings.py

The script uses localhost ports 8123 and 8125.
It uses the default local ClickHouse credentials
unless CLICKHOUSE_PASSWORD is set.

## Validation

    SELECT count() AS total_papers,
           countIf(length(embedding) = 384) AS valid_embeddings,
           countIf(empty(embedding)) AS missing_embeddings
    FROM arxiv.papers;

## Experimental Results

Tested locally on a four-node ClickHouse cluster
with two shards and two replicas per shard.

- Total papers: 1000
- Valid embeddings: 1000
- Missing embeddings: 0
- Shard 1: 491 papers per replica
- Shard 2: 509 papers per replica
- Minimum L2 norm: 0.9999998
- Maximum L2 norm: 1.0000002
- Average L2 norm: approximately 1.0

All four replicas contained the expected number
of 384-dimensional embeddings.

## Limitations

The current implementation has been validated on
1000 arXiv papers. Mutation-based updates may be
expensive for larger datasets. Generating embeddings
before bulk insertion should be considered for the
final 1GB+ dataset.

HNSW indexing and KNN retrieval are separate
components of the project.
