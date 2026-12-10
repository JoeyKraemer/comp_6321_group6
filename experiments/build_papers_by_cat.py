"""Build arxiv_minilm.papers_by_cat: the full 1.5M-paper MiniLM corpus, sharded by primary category.

Side by side with arxiv_minilm.papers (sharded by id); nothing existing is modified.
Safe to re-run: without --recreate it refuses to touch a non-empty table.

    CLICKHOUSE_PASSWORD=... python build_papers_by_cat.py            # create, copy, index
    CLICKHOUSE_PASSWORD=... python build_papers_by_cat.py --recreate # drop the copy and redo it
"""
import argparse
import time

import common as C

DB = "arxiv_minilm"
SRC = f"{DB}.papers"
LOCAL = f"{DB}.papers_by_cat_local"
DIST = f"{DB}.papers_by_cat"
CLUSTER = "comp6321_cluster"
DDL = {"distributed_ddl_task_timeout": 3600, "allow_experimental_vector_similarity_index": 1}

ap = argparse.ArgumentParser()
ap.add_argument("--recreate", action="store_true", help="drop the copy first")
ap.add_argument("--chunks", type=int, default=16, help="copy in N pieces (id %% N) to bound memory and show progress")
ap.add_argument("--skip-index", action="store_true")
args = ap.parse_args()

c = C.client(timeout=7200)


def count(table):
    return c.query(f"SELECT count() FROM {table}").result_rows[0][0]


if args.recreate:
    for t in (DIST, LOCAL):
        c.command(f"DROP TABLE IF EXISTS {t} ON CLUSTER {CLUSTER} SYNC", settings=DDL)
    c.command(f"DROP TABLE IF EXISTS {DIST} SYNC")  # the coordinator is not in the cluster

COLUMNS = """(
    id UInt64, arxiv_id String, title String, abstract String,
    categories Array(String), primary_category String, published Date,
    embedding Array(Float32), updated_at DateTime
)"""
DIST_ENGINE = f"ENGINE = Distributed({CLUSTER}, {DB}, papers_by_cat_local, cityHash64(primary_category))"

c.command(f"""CREATE TABLE IF NOT EXISTS {LOCAL} ON CLUSTER {CLUSTER} {COLUMNS}
ENGINE = ReplicatedMergeTree('/clickhouse/tables/{{shard}}/{DB}/papers_by_cat_local', '{{replica}}')
ORDER BY id""", settings=DDL)
# Explicit columns, not `AS {LOCAL}`: the coordinator is data-less, so it has no local table to copy from.
c.command(f"CREATE TABLE IF NOT EXISTS {DIST} ON CLUSTER {CLUSTER} {COLUMNS} {DIST_ENGINE}", settings=DDL)
# The coordinator is not a member of the cluster, so ON CLUSTER does not reach it.
c.command(f"CREATE TABLE IF NOT EXISTS {DIST} {COLUMNS} {DIST_ENGINE}")

src_rows = count(SRC)
have = count(DIST)
if have and not args.recreate:
    raise SystemExit(f"{DIST} already has {have:,} rows; use --recreate to rebuild")
print(f"source {SRC}: {src_rows:,} rows", flush=True)

t0 = time.time()
for n in range(args.chunks):
    c.command(
        f"""INSERT INTO {DIST}
        SELECT id, arxiv_id, title, abstract, categories, arrayElement(categories, 1),
               published, embedding, updated_at
        FROM {SRC} WHERE id % {args.chunks} = {n}""",
        # parallel_distributed_insert_select=0 is essential: this server defaults to 2, which makes every
        # shard copy its own rows into its own local table and never reshards by the new key.
        settings={"distributed_foreground_insert": 1, "max_insert_threads": 2,
                  "parallel_distributed_insert_select": 0})
    print(f"chunk {n + 1}/{args.chunks} done, {time.time() - t0:.0f}s", flush=True)

# Replicas fetch parts asynchronously; counting before they converge reads a lagging replica.
c.command(f"SYSTEM SYNC REPLICA ON CLUSTER {CLUSTER} {LOCAL}", settings=DDL)
copied = count(DIST)
print(f"copied {copied:,} / {src_rows:,}", flush=True)
if copied != src_rows:
    raise SystemExit("row count mismatch, not building the index")

split = c.query(f"SELECT count() FROM (SELECT primary_category FROM {DIST} GROUP BY primary_category "
                "HAVING uniqExact(shardNum()) > 1)").result_rows[0][0]
print(f"categories stored on more than one shard: {split} (must be 0)")
if split:
    raise SystemExit("rows were not resharded by primary_category")

if not args.skip_index:
    t1 = time.time()
    c.command(f"ALTER TABLE {LOCAL} ON CLUSTER {CLUSTER} ADD INDEX IF NOT EXISTS vec_idx embedding "
              "TYPE vector_similarity('hnsw', 'cosineDistance', 384, 'bf16', 32, 128) "
              "GRANULARITY 100000000", settings=DDL)
    c.command(f"ALTER TABLE {LOCAL} ON CLUSTER {CLUSTER} MATERIALIZE INDEX vec_idx",
              settings={**DDL, "mutations_sync": 2})
    print(f"index built in {time.time() - t1:.0f}s", flush=True)

print("\nrows per shard (the skew):")
for shard, n in c.query(f"SELECT shardNum(), count() FROM {DIST} GROUP BY 1 ORDER BY 1").result_rows:
    print(f"  shard {shard}: {n:,}")
