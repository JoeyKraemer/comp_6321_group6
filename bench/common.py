"""Shared helpers for the benchmark scripts."""

import os

import clickhouse_connect

NODES = {
    "bench-1": int(os.getenv("BENCH_PORT_1", "18123")),
    "bench-2": int(os.getenv("BENCH_PORT_2", "18124")),
    "bench-3": int(os.getenv("BENCH_PORT_3", "18125")),
}
NODE_NAMES = list(NODES)
COORDINATOR = "bench-1"
PASSWORD = os.getenv("CLICKHOUSE_PASSWORD", "clickhouse")
DB = "bench"
INDEX = "vec_idx"
QUANTIZATIONS = ("f32", "f16", "bf16", "i8")

# The coordinator is also shard 1. On ClickHouse 25.3 its local shard skips the
# vector index unless every shard is queried over the network.
QUERY_SETTINGS = {"prefer_localhost_replica": 0}
EXACT_SETTINGS = {**QUERY_SETTINGS, "query_plan_try_use_vector_search": 0}

CACHE_DROPS = (
    "SYSTEM DROP MARK CACHE",
    "SYSTEM DROP UNCOMPRESSED CACHE",
    "SYSTEM DROP SKIPPING INDEX CACHE",           # 25.4+
    "SYSTEM DROP VECTOR SIMILARITY INDEX CACHE",  # 25.5+: loaded HNSW graphs
    "SYSTEM DROP PRIMARY INDEX CACHE",
    "SYSTEM DROP PAGE CACHE",
    "SYSTEM DROP MMAP CACHE",
    "SYSTEM DROP QUERY CACHE",
)


def client(node=COORDINATOR, **kwargs):
    return clickhouse_connect.get_client(
        host=os.getenv("BENCH_HOST", "127.0.0.1"),
        port=NODES[node],
        username="default",
        password=PASSWORD,
        **kwargs,
    )


def nodes_for(shards):
    return NODE_NAMES[:shards]


def local_table(shards):
    return f"{DB}.papers_local_{shards}s"


def dist_table(shards):
    return f"{DB}.papers_{shards}s"


DIMENSIONS = 384


def index_type(quantization, server_version="25.3"):
    """HNSW index definition. 25.3 takes (method, distance, quantization, M, ef_construction);
    later versions (checked on 25.8) also require the vector dimension after the distance."""
    major, minor = (int(x) for x in server_version.split(".")[:2])
    if (major, minor) <= (25, 3):
        return f"vector_similarity('hnsw', 'cosineDistance', '{quantization}', 32, 128)"
    return f"vector_similarity('hnsw', 'cosineDistance', {DIMENSIONS}, '{quantization}', 32, 128)"


def server_version(node=COORDINATOR):
    c = client(node)
    version = c.query("SELECT version()").result_rows[0][0]
    c.close()
    return version


def drop_caches():
    """Drop ClickHouse's caches on every node. The OS page cache is not dropped.

    Statements the server version does not know are skipped (25.3 has no
    skipping-index or vector-index cache: it reloads HNSW graphs on every query).
    """
    for node in NODE_NAMES:
        c = client(node)
        for statement in CACHE_DROPS:
            try:
                c.command(statement)
            except Exception as exc:  # noqa: BLE001
                if "SYNTAX_ERROR" not in str(exc) and "Syntax error" not in str(exc):
                    raise
        c.close()
