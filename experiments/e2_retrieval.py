"""E2: exact scan vs HNSW on the 1.5M corpus, per embedding model.

Ground truth = exact cosine scan (HNSW disabled). For each held-out query paper we record latency,
rows read, and Recall@10 of HNSW against the exact top 10, for a sweep of hnsw_candidate_list_size_for_search.
"""
import argparse
import csv

import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--stamp")
ap.add_argument("--queries", type=int, default=200, help="queries per arm (exact scan is slow)")
ap.add_argument("--ef", type=int, nargs="+", default=[16, 32, 64, 128, 256, 512])
ap.add_argument("--repeats", type=int, default=1)
args = ap.parse_args()
out = C.run_dir("e2_retrieval", args.stamp)
c = C.client()
C.warm(c)
rows = []
tops = {}
for arm in C.ARMS:
    qs = C.load_queries(arm, args.queries)
    print(f"[{arm}] exact scan x{len(qs)}", flush=True)
    truth = {}
    for qid, v in qs:
        ids, ms, read = C.search(c, arm, v, C.EXACT)
        truth[qid] = ids
        rows.append(dict(arm=arm, method="exact", ef="", qid=qid, latency_ms=ms, rows_read=read, recall=1.0))
    for ef in args.ef:
        print(f"[{arm}] hnsw ef={ef}", flush=True)
        settings = {**C.ANN, "hnsw_candidate_list_size_for_search": ef}
        for rep in range(args.repeats):
            for qid, v in qs:
                ids, ms, read = C.search(c, arm, v, settings)
                rec = len(set(ids) & set(truth[qid])) / C.K
                rows.append(dict(arm=arm, method="hnsw", ef=ef, qid=qid, latency_ms=ms, rows_read=read, recall=rec))
                if ef == 256 and rep == 0:
                    tops.setdefault(arm, {})[qid] = ids
    tops.setdefault(arm + "_exact", {}).update(truth)
with open(out / "retrieval.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
C.save_json(out / "top10.json", tops)
C.save_json(out / "run.json", {"args": vars(args), "environment": C.environment()})
import numpy as np
for arm in C.ARMS:
    for method, ef in [("exact", "")] + [("hnsw", e) for e in args.ef]:
        sel = [r for r in rows if r["arm"] == arm and r["method"] == method and r["ef"] == ef]
        print(f"{arm:7s} {method:5s} ef={str(ef):>4s} p50={np.median([r['latency_ms'] for r in sel]):7.1f} ms "
              f"p95={C.percentile([r['latency_ms'] for r in sel], 95):7.1f} ms "
              f"recall@10={np.mean([r['recall'] for r in sel]):.3f}")
print("->", out)
