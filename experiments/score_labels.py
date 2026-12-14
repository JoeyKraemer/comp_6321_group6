"""Score the two embedding models once relevance labels exist.

Input: eval/relevance_pool.csv with the 'relevant' column filled (0 = no, 1 = relevant, 2 = highly relevant),
and the question_runs.json of an E5 run. Reports nDCG@10, Recall@10 (of the pooled relevant papers) and
MRR@10 per model and split, plus a paired bootstrap 95% interval of the difference (Qwen3 - MiniLM).
"""
import argparse
import csv
import math
from collections import defaultdict

import numpy as np

import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--stamp")
ap.add_argument("--labels", default=str(C.ROOT / "eval" / "relevance_pool.csv"))
ap.add_argument("--split", choices=["dev", "test", "all"], default="all")
args = ap.parse_args()
d = (C.RESULTS / args.stamp / "e5_questions") if args.stamp else C.latest("e5_questions")
runs = __import__("json").load(open(d / "question_runs.json"))
gain = defaultdict(dict)
for r in csv.DictReader(open(args.labels)):
    if r["relevant"].strip() != "":
        gain[r["qid"]][r["arxiv_id"]] = int(r["relevant"])
runs = [r for r in runs if r["qid"] in gain and (args.split == "all" or r["split"] == args.split)]
if not runs:
    raise SystemExit("No labelled questions yet.")


def metrics(ids, g):
    rel = {a for a, v in g.items() if v > 0}
    dcg = sum(g.get(a, 0) / math.log2(i + 2) for i, a in enumerate(ids))
    ideal = sorted(g.values(), reverse=True)[:len(ids)]
    idcg = sum(v / math.log2(i + 2) for i, v in enumerate(ideal))
    rr = next((1 / (i + 1) for i, a in enumerate(ids) if a in rel), 0.0)
    return dict(ndcg=dcg / idcg if idcg else 0.0, recall=len(rel & set(ids)) / len(rel) if rel else 0.0, mrr=rr)


per = {arm: [metrics(r[arm]["ids"], gain[r["qid"]]) for r in runs] for arm in C.ARMS}
rng = np.random.default_rng(6231)
print(f"{len(runs)} labelled questions ({args.split})")
for m in ("ndcg", "recall", "mrr"):
    a = np.array([x[m] for x in per["minilm"]]); b = np.array([x[m] for x in per["qwen3"]])
    diff = b - a
    boots = [rng.choice(diff, len(diff)).mean() for _ in range(5000)]
    print(f"{m:7s} minilm={a.mean():.3f} qwen3={b.mean():.3f} diff={diff.mean():+.3f} "
          f"95% CI [{np.percentile(boots, 2.5):+.3f}, {np.percentile(boots, 97.5):+.3f}]")
