"""Shared helpers for the experiment scripts (see README.md in this folder)."""

import glob
import json
import os
import platform
import subprocess
import time
from pathlib import Path

import clickhouse_connect
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
RESULTS = Path(os.getenv("EXPERIMENT_RESULTS", ROOT / "experiments" / "results"))
EMBEDDING_ROOT = Path(os.getenv("EMBEDDING_ROOT", ROOT / ".embeddings" / "embedding_ab_1_5m"))

COORDINATOR = os.getenv("CLICKHOUSE_HOST", "192.168.122.150")
WORKERS = {  # libvirt domain -> (address, shard, replica)
    "ch-worker1": ("192.168.122.19", 1, 1),
    "ch-worker2": ("192.168.122.130", 1, 2),
    "ch-worker3": ("192.168.122.220", 2, 1),
    "ch-worker4": ("192.168.122.184", 2, 2),
}
KEEPER_VM = "ch-keeper"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")

ARMS = {
    "minilm": dict(db="arxiv_minilm", run="all-minilm_practical", dim=384,
                   ollama="locusai/all-minilm-l6-v2", query_format="raw"),
    "qwen3": dict(db="arxiv_qwen3", run="qwen3_practical", dim=1024,
                  ollama="qwen3-embedding:0.6b", query_format="qwen3-paper"),
}
K = 10
ANN = {"prefer_localhost_replica": 0}                       # coordinator holds no data
EXACT = {**ANN, "query_plan_try_use_vector_search": 0}      # full scan, ground truth


def password():
    pw = os.getenv("CLICKHOUSE_PASSWORD")
    if not pw:
        raise SystemExit("Set CLICKHOUSE_PASSWORD (demo value is in docker/environmentals/*.env)")
    return pw


def client(host=None, timeout=300):
    return clickhouse_connect.get_client(host=host or COORDINATOR, port=8123, username="default",
                                         password=password(), send_receive_timeout=timeout,
                                         connect_timeout=10)


def search_sql(arm, k=K):
    return (f"SELECT arxiv_id FROM {ARMS[arm]['db']}.papers "
            f"ORDER BY cosineDistance(embedding, {{q:Array(Float32)}}) LIMIT {k}")


def search(c, arm, vector, settings=ANN, k=K):
    """Returns (ids, latency_ms, rows_read)."""
    t0 = time.perf_counter()
    r = c.query(search_sql(arm, k), parameters={"q": vector}, settings=settings)
    ms = (time.perf_counter() - t0) * 1000
    return [row[0] for row in r.result_rows], ms, int(r.summary.get("read_rows", 0))


def load_queries(arm, n=None):
    """Held-out query papers (not in the corpus) with their embeddings, in a fixed order."""
    rows = []
    for f in sorted(glob.glob(str(EMBEDDING_ROOT / ARMS[arm]["run"] / "queries" / "*.parquet"))):
        if "embedding" not in pq.ParquetFile(f).schema_arrow.names:
            continue  # some query shards carry ids only
        t = pq.read_table(f, columns=["arxiv_id", "embedding"]).to_pylist()
        rows += [(r["arxiv_id"], [float(x) for x in r["embedding"]]) for r in t]
    rows.sort(key=lambda r: r[0])
    return rows[:n] if n else rows


def warm(c, arms=ARMS, passes=2):
    """Load every HNSW graph into the vector index cache (first query after a restart is slow)."""
    for arm in arms:
        q = load_queries(arm, 8)
        for _ in range(passes):
            for _, v in q:
                search(c, arm, v)


def run_dir(name, stamp=None):
    d = RESULTS / (stamp or time.strftime("%Y%m%d-%H%M%S")) / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def latest(name):
    runs = sorted(p for p in RESULTS.glob(f"*/{name}") if p.is_dir())
    if not runs:
        raise SystemExit(f"No results for {name} under {RESULTS}")
    return runs[-1]


def percentile(values, p):
    import numpy as np
    return float(np.percentile(values, p)) if len(values) else float("nan")


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60).stdout.strip()
    except Exception as e:  # noqa: BLE001
        return f"unavailable: {e}"


def environment():
    """Everything a reader needs to interpret the numbers."""
    c = client()
    env = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "git_commit": sh(f"git -C {ROOT} rev-parse --short HEAD"),
        "host": f"{platform.node()} / {platform.platform()}",
        "clickhouse_version": c.query("SELECT version()").result_rows[0][0],
        "vms": {},
    }
    for dom in [*WORKERS, KEEPER_VM]:
        info = sh(f"virsh -c qemu:///system dominfo {dom}")
        get = lambda key: next((l.split(":", 1)[1].strip() for l in info.splitlines()  # noqa: E731
                                if l.startswith(key)), "?")
        env["vms"][dom] = {"vcpus": get("CPU(s)"), "max_memory": get("Max memory")}
    env["worker_container_limits"] = sh(
        f"grep -h -E 'WORKER_CPUS|WORKER_MEMORY' {ROOT}/docker/environmentals/ch-worker-1.env")
    env["settings"] = {r[0]: r[1] for r in c.query(
        "SELECT name, value FROM system.settings WHERE name IN "
        "('hnsw_candidate_list_size_for_search','max_threads')").result_rows}
    env["server_settings"] = {r[0]: r[1] for r in c.query(
        "SELECT name, value FROM system.server_settings WHERE name LIKE 'vector_similarity%'").result_rows}
    return env


def save_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=1, default=str))


def vm(action, dom):
    return sh(f"virsh -c qemu:///system {action} {dom}")


def vm_state(dom):
    return sh(f"virsh -c qemu:///system domstate {dom}")


def host_up(addr, timeout=2):
    try:
        clickhouse_connect.get_client(host=addr, port=8123, username="default", password=password(),
                                      connect_timeout=timeout, send_receive_timeout=timeout).query("SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False
