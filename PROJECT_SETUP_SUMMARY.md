# COMP 6321 Project Setup Summary

## Project

This Concordia COMP 6321 group project explores ClickHouse as a distributed embeddings store for semantic search over arXiv papers. The planned application combines ClickHouse vector retrieval with a LangGraph conversational RAG layer.

## Current architecture

- Four ClickHouse nodes arranged as **2 shards × 2 replicas**:
  - Shard 1: `clickhouse-1` and `clickhouse-2`
  - Shard 2: `clickhouse-3` and `clickhouse-4`
- ClickHouse Keeper coordinates replicated-table metadata and replication logs.
- `arxiv.papers_local` uses `ReplicatedMergeTree`.
- `arxiv.papers` uses `Distributed` and routes inserts by `cityHash64(id)`.
- LangGraph is included as a minimal placeholder; it is not yet connected to ClickHouse retrieval.

Each replica stores the same shard data. If one ClickHouse node fails, its partner can serve that shard. If both replicas of a shard fail, that shard is unavailable and a query across the full distributed table fails.

## Start and manage the stack

```bash
./cluster.sh up
./cluster.sh status
./cluster.sh init
./cluster.sh load
./cluster.sh test-failover
./cluster.sh down
```

`up` starts the Compose services, waits for ClickHouse nodes, and applies the schema. `init` reapplies the schema. `load` imports the dataset. `down` stops services without deleting named volumes; `docker compose down --volumes` removes persistent data.

The default local ClickHouse credentials are `default` / `clickhouse`. For a custom password:

```bash
CLICKHOUSE_PASSWORD='your-local-password' ./cluster.sh up
```

Useful interfaces:

- ClickHouse Play UI: `http://localhost:8123/play`
- LangGraph API docs: `http://localhost:2024/docs`

## Dataset and SQL setup

The local dataset is expected at:

```text
data/arxiv-metadata-oai-snapshot.json
```

It is a roughly 5.7 GB JSON Lines file, is git-ignored, and is bind-mounted into ClickHouse's `user_files` directory. The SQL scripts are tracked in the repository:

- `sql/init.sql` creates the replicated local table and distributed table.
- `sql/load_arxiv.sql` reads the JSON Lines dataset and inserts into `arxiv.papers`.

The loader hashes arXiv's string IDs into `UInt64`, splits the whitespace-separated category field into an array, and loads titles and abstracts. The source dataset has no embeddings, so the vector column starts empty; embeddings must be generated and populated before semantic vector search is possible. `./cluster.sh load` appends rows, so avoid rerunning it unless inserting the dataset again is intended.

## Automated failover test

Run:

```bash
./cluster.sh test-failover
```

The test creates isolated temporary tables and rows, then:

1. Confirms a distributed query returns one row from each shard.
2. Stops `clickhouse-1` and confirms the query returns the same rows via its replica.
3. Stops `clickhouse-2` as well and confirms the distributed query fails because both replicas of shard 1 are unavailable.
4. Confirms shard 2 remains directly queryable.
5. Restarts the stopped nodes, verifies the full query result recovers, and removes the temporary test tables.

The test passed in this chat, and all nodes were running afterward. Avoid running it while others are using this Compose cluster because it temporarily stops `clickhouse-1` and `clickhouse-2`.

## Fault-tolerance scope and limitations

This setup demonstrates ClickHouse-node failover and replicated data recovery. It does not protect against failure of a physical host or disk, because the local Compose nodes share the same host. It also has only one Keeper instance, which is a coordination single point of failure. A production-grade deployment would need an appropriate Keeper quorum and nodes placed across independent failure domains.

## Other project files

- `README.md`: repository setup, architecture, and usage instructions.
- `distributed-vector-search-in-clickhouse-course-project-proposal.md`: project proposal, experiments, team split, and timeline.
- `distributed-clickhouse-fault-tolerance.excalidraw`: diagram of the current two-shard, two-replica setup.
- `.gitignore`: excludes local dataset, credentials, generated Python files, and local LangGraph state.
