"""E5: run the 100 evaluation questions through both embedding models (retrieval only, no chat model).

Needs Ollama (query embedding). Saves the top 10 per question and model with latency and the overlap
between the models, and writes a pooled, blinded labelling sheet to eval/ (model identity is kept in a
separate key file so raters cannot see which model found which paper).
"""
import argparse
import csv
import math
import random
import re

import numpy as np
import requests

import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--stamp")
ap.add_argument("--k", type=int, default=10)
ap.add_argument("--write-pool", action="store_true", help="overwrite eval/relevance_pool.csv")
ap.add_argument("--questions", default=str(C.ROOT / "eval" / "questions.md"))
args = ap.parse_args()
out = C.run_dir("e5_questions", args.stamp)

qs = []
for line in open(args.questions):
    m = re.match(r"\|\s*([A-Z]\d{2})\s*\|\s*([^|]+?)\s*\|\s*(.+?)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*(dev|test)\s*\|", line)
    if m:
        qs.append(dict(qid=m[1], type=m[2], question=m[3], tool=m[4], filter=m[5], split=m[6]))
print(len(qs), "questions")


def embed(arm, text):
    meta = C.ARMS[arm]
    if meta["query_format"] == "qwen3-paper":
        text = ("Instruct: Given a research paper title and abstract, retrieve semantically relevant "
                f"research papers.\nQuery: {text}")
    t0 = __import__("time").perf_counter()
    r = requests.post(f"{C.OLLAMA_URL}/api/embed", json={"model": meta["ollama"], "input": text,
                      "options": {"num_ctx": 8192}}, timeout=120)
    r.raise_for_status()
    v = np.array(r.json()["embeddings"][0], dtype=float)
    ms = (__import__("time").perf_counter() - t0) * 1000
    assert len(v) == meta["dim"], (arm, len(v))
    return (v / np.linalg.norm(v)).tolist(), ms


c = C.client()
C.warm(c)
settings = {**C.ANN, "hnsw_candidate_list_size_for_search": 256}
runs = []
for q in qs:
    rec = dict(q)
    for arm in C.ARMS:
        v, embed_ms = embed(arm, q["question"])
        ids, search_ms, read = C.search(c, arm, v, settings, args.k)
        rec[arm] = dict(ids=ids, embed_ms=embed_ms, search_ms=search_ms, rows_read=read)
    a, b = set(rec["minilm"]["ids"]), set(rec["qwen3"]["ids"])
    rec["overlap_at_k"] = len(a & b) / args.k
    runs.append(rec)
    print(q["qid"], f"overlap={rec['overlap_at_k']:.1f}", flush=True)
C.save_json(out / "question_runs.json", runs)

# pooled, blinded labelling sheet
rng = random.Random(6231)
pool, key = [], []
for rec in runs:
    ids = list(dict.fromkeys(rec["minilm"]["ids"] + rec["qwen3"]["ids"]))
    info = {r[0]: (r[1], r[2]) for r in c.query(
        "SELECT arxiv_id, title, substring(abstract, 1, 400) FROM arxiv_minilm.papers WHERE arxiv_id IN {ids:Array(String)}",
        parameters={"ids": ids}).result_rows}
    rng.shuffle(ids)
    for aid in ids:
        pool.append(dict(qid=rec["qid"], question=rec["question"], arxiv_id=aid,
                         title=info.get(aid, ("", ""))[0], abstract_start=info.get(aid, ("", ""))[1],
                         relevant="", rater=""))
        key.append(dict(qid=rec["qid"], arxiv_id=aid,
                        minilm_rank=rec["minilm"]["ids"].index(aid) + 1 if aid in rec["minilm"]["ids"] else "",
                        qwen3_rank=rec["qwen3"]["ids"].index(aid) + 1 if aid in rec["qwen3"]["ids"] else ""))
pool_path = C.ROOT / "eval" / "relevance_pool.csv"
targets = [(out / "pool_key.csv", key)]
if not pool_path.exists() or args.write_pool:  # never overwrite a sheet people may already be labelling
    targets.insert(0, (pool_path, pool))
else:
    print(f"{pool_path} exists: left untouched (use --write-pool to replace it)")
for path, rows in targets:
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
print(f"pool: {len(pool)} candidate papers")
print("mean overlap@10", np.mean([r["overlap_at_k"] for r in runs]))
print("->", out)
