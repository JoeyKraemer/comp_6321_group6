"""E4: failover. A background client queries through the coordinator (both embedding arms) while worker
VMs are shut down or power-cut. Records per-query latency / errors / result overlap with the all-up
baseline, detection and recovery times, partial results when a whole shard is gone, and the write path.

DESTRUCTIVE to availability: stops and starts the worker VMs through virsh. Everything is restarted at
the end (also on Ctrl-C). Do not run while someone else uses the cluster.
"""
import argparse
import json
import os
import threading
import time

import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--stamp")
ap.add_argument("--scenarios", nargs="+", default=None, help="subset by name")
ap.add_argument("--pre", type=float, default=15, help="seconds of steady load before the failure")
ap.add_argument("--hold", type=float, default=40, help="seconds the node stays down (after it is unreachable)")
ap.add_argument("--post", type=float, default=15, help="seconds of load after the replicas are in sync")
args = ap.parse_args()

SCENARIOS = {
    "baseline": dict(kill=None, vms=[]),
    "graceful_one_worker": dict(kill="shutdown", vms=["ch-worker1"]),
    "hard_one_worker": dict(kill="destroy", vms=["ch-worker3"]),
    "one_replica_per_shard": dict(kill="destroy", vms=["ch-worker2", "ch-worker4"]),
    "write_path_one_worker": dict(kill="destroy", vms=["ch-worker4"], write=True),
    "whole_shard_down": dict(kill="destroy", vms=["ch-worker1", "ch-worker2"], partial=True),
}
names = args.scenarios or list(SCENARIOS)
out = C.run_dir("e4_failover", args.stamp)
c = C.client()
NQ = 100
queries = {arm: C.load_queries(arm, NQ) for arm in C.ARMS}
SET = {**C.ANN, "hnsw_candidate_list_size_for_search": 256}
ADDR = {d: v[0] for d, v in C.WORKERS.items()}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def all_up():
    return all(C.vm_state(d) == "running" for d in [*C.WORKERS, C.KEEPER_VM])


def ensure_up(timeout=240):
    for d in [*C.WORKERS, C.KEEPER_VM]:
        if C.vm_state(d) != "running":
            C.vm("start", d)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if all(C.host_up(a) for a in [*ADDR.values(), C.COORDINATOR]):
            return True
        time.sleep(2)
    for d in C.WORKERS:  # containers did not come back by themselves
        if not C.host_up(ADDR[d]) and os.getenv("SSHPASS"):
            C.sh(f"cd {C.ROOT} && sshpass -e scripts/vm-docker.sh start worker-{d[-1]}")
    return all(C.host_up(a) for a in [*ADDR.values(), C.COORDINATOR])


def synced(dom):
    try:
        r = C.client(ADDR[dom], timeout=5).query(
            "SELECT max(is_readonly), max(absolute_delay), sum(queue_size) FROM system.replicas "
            "WHERE database IN ('arxiv_minilm','arxiv_qwen3')").result_rows[0]
        return r[0] == 0 and r[1] == 0 and r[2] == 0
    except Exception:  # noqa: BLE001
        return False


# reference answers with everything up
log("reference answers")
assert ensure_up(), "cluster not healthy"
C.warm(c)
ref = {arm: {qid: C.search(c, arm, v, SET)[0] for qid, v in qs} for arm, qs in queries.items()}


class Load(threading.Thread):
    def __init__(self, t0, settings=SET):
        super().__init__(daemon=True)
        self.t0, self.settings, self.stop_flag, self.samples = t0, settings, False, []

    def run(self):
        cl = C.client(timeout=30)
        i = 0
        while not self.stop_flag:
            arm = list(C.ARMS)[i % 2]
            qid, v = queries[arm][(i // 2) % NQ]
            i += 1
            t = time.time() - self.t0
            try:
                ids, ms, _ = C.search(cl, arm, v, self.settings)
                self.samples.append(dict(t=t, arm=arm, ms=ms, ok=1, overlap=len(set(ids) & set(ref[arm][qid])) / C.K))
            except Exception as e:  # noqa: BLE001
                self.samples.append(dict(t=t, arm=arm, ms=(time.time() - self.t0 - t) * 1000, ok=0, overlap=0,
                                         error=str(e)[:120]))
                time.sleep(0.2)


class Writer(threading.Thread):
    """Inserts batches through the coordinator's Distributed table; counts accepted batches."""
    def __init__(self, t0):
        super().__init__(daemon=True)
        self.t0, self.stop_flag, self.batches = t0, False, []

    def run(self):
        cl = C.client(timeout=30)
        n = 0
        while not self.stop_flag:
            ids = list(range(n * 1000 + 1, n * 1000 + 501))
            t = time.time() - self.t0
            try:
                cl.insert("failover_test.events", [[i, f"batch{n}"] for i in ids], column_names=["id", "payload"],
                          settings={"distributed_foreground_insert": 1, "insert_distributed_sync": 1})
                self.batches.append(dict(t=t, n=n, rows=len(ids), ok=1))
            except Exception as e:  # noqa: BLE001
                self.batches.append(dict(t=t, n=n, rows=len(ids), ok=0, error=str(e)[:120]))
            n += 1
            time.sleep(1)


def setup_write_table():
    ddl = {"distributed_ddl_task_timeout": 60}
    c.command("CREATE DATABASE IF NOT EXISTS failover_test ON CLUSTER comp6321_cluster", settings=ddl)
    c.command("DROP TABLE IF EXISTS failover_test.events ON CLUSTER comp6321_cluster SYNC", settings=ddl)
    c.command("DROP TABLE IF EXISTS failover_test.events_local ON CLUSTER comp6321_cluster SYNC", settings=ddl)
    c.command("CREATE TABLE failover_test.events_local ON CLUSTER comp6321_cluster (id UInt64, payload String) "
              "ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/failover_test/events_local','{replica}') "
              "ORDER BY id", settings=ddl)
    c.command("CREATE TABLE failover_test.events ON CLUSTER comp6321_cluster (id UInt64, payload String) "
              "ENGINE = Distributed(comp6321_cluster, failover_test, events_local, cityHash64(id))", settings=ddl)
    c.command("CREATE DATABASE IF NOT EXISTS failover_test")
    c.command("DROP TABLE IF EXISTS failover_test.events SYNC")
    c.command("CREATE TABLE failover_test.events (id UInt64, payload String) "
              "ENGINE = Distributed(comp6321_cluster, failover_test, events_local, cityHash64(id))")


def drop_write_table():
    ddl = {"distributed_ddl_task_timeout": 60}
    c.command("DROP TABLE IF EXISTS failover_test.events SYNC")
    c.command("DROP DATABASE IF EXISTS failover_test ON CLUSTER comp6321_cluster SYNC", settings=ddl)


def partial_results(vms):
    """Whole shard down: default query errors; skip_unavailable_shards returns the surviving shard only."""
    res = []
    for arm, qs in queries.items():
        for qid, v in qs[:20]:
            try:
                ids, ms, _ = C.search(c, arm, v, {**SET, "skip_unavailable_shards": 1})
                res.append(dict(arm=arm, ms=ms, retained=len(set(ids) & set(ref[arm][qid])) / C.K, returned=len(ids)))
            except Exception as e:  # noqa: BLE001
                res.append(dict(arm=arm, error=str(e)[:120]))
    return res


results = {}
try:
    for name in names:
        sc = SCENARIOS[name]
        log(f"=== {name}: {sc['kill']} {sc['vms']}")
        assert ensure_up()
        C.warm(c)
        time.sleep(5)
        if sc.get("write"):
            setup_write_table()
        t0 = time.time()
        load = Load(t0); load.start()
        writer = Writer(t0) if sc.get("write") else None
        if writer: writer.start()
        mk = {}
        time.sleep(args.pre)
        extra = {}
        if sc["kill"]:
            mk["t_kill"] = time.time() - t0
            for d in sc["vms"]:
                C.vm(sc["kill"], d)
            while time.time() - t0 < mk["t_kill"] + 180 and any(C.host_up(ADDR[d], 1) for d in sc["vms"]):
                time.sleep(0.5)
            mk["t_unreachable"] = time.time() - t0
            log("unreachable after", round(mk["t_unreachable"] - mk["t_kill"], 1), "s")
            time.sleep(args.hold / 2)
            if sc.get("partial"):
                extra["partial_results"] = partial_results(sc["vms"])
            time.sleep(args.hold / 2)
            mk["t_restart_cmd"] = time.time() - t0
            for d in sc["vms"]:
                if C.vm_state(d) != "running":
                    C.vm("start", d)
            for d in sc["vms"]:
                while not C.host_up(ADDR[d], 1) and time.time() - t0 < mk["t_restart_cmd"] + 240:
                    time.sleep(0.5)
            mk["t_http_up"] = time.time() - t0
            while not all(synced(d) for d in sc["vms"]) and time.time() - t0 < mk["t_http_up"] + 300:
                time.sleep(1)
            mk["t_synced"] = time.time() - t0
            log("http up", round(mk["t_http_up"] - mk["t_restart_cmd"], 1), "s, synced",
                round(mk["t_synced"] - mk["t_restart_cmd"], 1), "s after restart")
        time.sleep(args.post)
        load.stop_flag = True
        if writer: writer.stop_flag = True
        load.join(); 
        if writer: writer.join()
        if writer:
            time.sleep(5)
            counts = {}
            for d, a in ADDR.items():
                try:
                    counts[d] = C.client(a, timeout=20).query("SELECT count() FROM failover_test.events_local").result_rows[0][0]
                except Exception as e:  # noqa: BLE001
                    counts[d] = f"error: {str(e)[:80]}"
            extra["write"] = dict(batches=writer.batches, replica_counts=counts,
                                  accepted_rows=sum(b["rows"] for b in writer.batches if b["ok"]),
                                  attempted_rows=sum(b["rows"] for b in writer.batches),
                                  total_via_coordinator=c.query("SELECT count() FROM failover_test.events").result_rows[0][0])
            drop_write_table()
        results[name] = dict(scenario=sc, markers=mk, samples=load.samples, **extra)
        C.save_json(out / f"{name}.json", results[name])
        ok = [s for s in load.samples if s["ok"]]
        log(f"{name}: {len(load.samples)} queries, {len(load.samples)-len(ok)} errors, "
            f"min overlap {min((s['overlap'] for s in ok), default=0):.2f}")
        time.sleep(5)
finally:
    log("restoring all VMs")
    ensure_up()
    prev = json.load(open(out / "run.json")) if (out / "run.json").exists() else {}
    C.save_json(out / "run.json", {"args": vars(args), "scenarios": sorted(set(prev.get("scenarios", [])) | set(results)),
                                   "environment": C.environment()})
print("->", out)
