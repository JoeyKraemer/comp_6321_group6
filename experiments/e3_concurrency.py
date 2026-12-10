"""E3: throughput and tail latency vs number of concurrent clients (HNSW, ef=256)."""
import argparse
import csv
import threading
import time

import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--stamp")
ap.add_argument("--clients", type=int, nargs="+", default=[1, 2, 4, 8, 16, 32])
ap.add_argument("--seconds", type=float, default=20)
args = ap.parse_args()
out = C.run_dir("e3_concurrency", args.stamp)
C.warm(C.client())
settings = {**C.ANN, "hnsw_candidate_list_size_for_search": 256}
rows = []
for arm in C.ARMS:
    qs = C.load_queries(arm, 200)
    for n in args.clients:
        lat, errs, lock = [], [0], threading.Lock()
        stop = time.time() + args.seconds

        def worker(i):
            cl = C.client()
            j = i
            while time.time() < stop:
                _, v = qs[j % len(qs)]; j += n
                try:
                    _, ms, _ = C.search(cl, arm, v, settings)
                    with lock: lat.append(ms)
                except Exception:  # noqa: BLE001
                    with lock: errs[0] += 1
        t0 = time.time()
        ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        [t.start() for t in ts]; [t.join() for t in ts]
        el = time.time() - t0
        r = dict(arm=arm, clients=n, queries=len(lat), errors=errs[0], qps=len(lat) / el,
                 p50_ms=C.percentile(lat, 50), p95_ms=C.percentile(lat, 95), p99_ms=C.percentile(lat, 99))
        rows.append(r)
        print(f"{arm:7s} clients={n:>3d} qps={r['qps']:7.1f} p50={r['p50_ms']:7.1f} p95={r['p95_ms']:7.1f} "
              f"p99={r['p99_ms']:7.1f} errors={r['errors']}", flush=True)
with open(out / "concurrency.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
C.save_json(out / "run.json", {"args": vars(args), "environment": C.environment()})
print("->", out)
