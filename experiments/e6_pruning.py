"""E6: shard pruning. Category-filtered vector search on three variants of the same MiniLM corpus.

  by_id        arxiv_minilm.papers          sharded by id        filter categories[1] = X  (cannot prune)
  by_cat_all   arxiv_minilm.papers_by_cat   sharded by category  pruning OFF               (asks every shard)
  by_cat_prune arxiv_minilm.papers_by_cat   sharded by category  pruning ON, forced       (asks the owning shard)

Per variant we record latency, rows read, shards actually contacted (from system.query_log) and
Recall@10 against an exact scan restricted to the same category. Needs experiments/build_papers_by_cat.py first.
"""
import argparse
import csv
import uuid

import numpy as np

import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--stamp")
ap.add_argument("--queries", type=int, default=30, help="query vectors per category")
ap.add_argument("--categories", type=int, default=8, help="how many categories to test")
ap.add_argument("--min-papers", type=int, default=2000)
ap.add_argument("--strategy", choices=["prefilter", "postfilter"], default="prefilter",
                help="vector_search_filter_strategy: prefilter (what the agent uses; filter, then scan the matching "
                     "rows) or postfilter (ANN first, filter after; returns fewer than k rows for selective filters)")
ap.add_argument("--condition-cache", action="store_true",
                help="leave ClickHouse's query condition cache on (default off: it remembers which granules matched a "
                     "WHERE, so after the first query a shard that owns no matching rows costs almost nothing, "
                     "which hides the cost of NOT pruning)")
args = ap.parse_args()

BASE, BYCAT = "arxiv_minilm.papers", "arxiv_minilm.papers_by_cat"
PRUNE = {"optimize_skip_unused_shards": 1, "force_optimize_skip_unused_shards": 1}
NOPRUNE = {"optimize_skip_unused_shards": 0}
K = C.K
STRATEGY = {"vector_search_filter_strategy": args.strategy,
            "use_query_condition_cache": 1 if args.condition_cache else 0}

out = C.run_dir(f"e6_pruning_{args.strategy}" + ("_ccache_on" if args.condition_cache else ""), args.stamp)
c = C.client()

# --- category -> shard map and skew -------------------------------------------------------
shard_sizes = c.query(f"SELECT shardNum(), count() FROM {BYCAT} GROUP BY 1 ORDER BY 1").result_rows
print("rows per shard (by category):", shard_sizes, flush=True)
cats = c.query(f"""SELECT primary_category, shardNum() AS s, count() AS n FROM {BYCAT}
                   GROUP BY primary_category, s HAVING n >= {args.min_papers} ORDER BY n DESC""").result_rows
# Mix: take the largest categories, then make sure both shards are represented.
chosen = cats[: args.categories // 2]
for cat in cats[args.categories // 2:]:
    if len(chosen) >= args.categories:
        break
    chosen.append(cat)
for shard in {s for _, s, _ in cats}:
    if not any(s == shard for _, s, _ in chosen):
        chosen.append(next(x for x in cats if x[1] == shard))
print("categories:", [(cat, f"shard{s}", n) for cat, s, n in chosen], flush=True)
C.save_json(out / "categories.json", {"shard_sizes": shard_sizes,
                                      "chosen": [dict(category=a, shard=b, papers=n) for a, b, n in chosen]})

qs = C.load_queries("minilm", args.queries)
SQL = {
    "by_id": (f"SELECT arxiv_id FROM {BASE} WHERE categories[1] = {{cat:String}} "
              "ORDER BY cosineDistance(embedding, {q:Array(Float32)}) LIMIT %d" % K),
    "by_cat": (f"SELECT arxiv_id FROM {BYCAT} WHERE primary_category = {{cat:String}} "
               "ORDER BY cosineDistance(embedding, {q:Array(Float32)}) LIMIT %d" % K),
}
VARIANTS = {
    "by_id": ("by_id", {**C.ANN, **STRATEGY}),
    "by_cat_all": ("by_cat", {**C.ANN, **STRATEGY, **NOPRUNE}),
    "by_cat_prune": ("by_cat", {**C.ANN, **STRATEGY, **PRUNE}),
}

# warm both graphs once so the first variant is not charged the cold-cache cost
C.warm(c, arms=["minilm"])
for _ in range(2):  # load the new table's HNSW graph on every shard (unfiltered, so both shards answer)
    for _, v in qs[:8]:
        c.query(f"SELECT arxiv_id FROM {BYCAT} ORDER BY cosineDistance(embedding, {{q:Array(Float32)}}) LIMIT {K}",
                parameters={"q": v}, settings=C.ANN)
for _, v in qs[:5]:
    for name, (key, settings) in VARIANTS.items():
        c.query(SQL[key], parameters={"cat": chosen[0][0], "q": v}, settings=settings)


def run(key, settings, cat, vec, qid):
    import time
    t0 = time.perf_counter()
    r = c.query(SQL[key], parameters={"cat": cat, "q": vec}, settings={**settings, "query_id": qid})
    return [row[0] for row in r.result_rows], (time.perf_counter() - t0) * 1000, int(r.summary.get("read_rows", 0))


rows = []
for cat, shard, n in chosen:
    print(f"== {cat} (shard {shard}, {n:,} papers)", flush=True)
    for qname, v in qs:
        truth, _, _ = run("by_cat", {**C.EXACT, **NOPRUNE, "use_query_condition_cache": 0}, cat, v, f"e6-{uuid.uuid4()}")  # exact, same category
        for name, (key, settings) in VARIANTS.items():
            qid = f"e6-{name}-{uuid.uuid4()}"
            ids, ms, read = run(key, settings, cat, v, qid)
            rows.append(dict(variant=name, category=cat, owner_shard=shard, papers=n, qid=qname, query_id=qid,
                             latency_ms=ms, rows_read=read, returned=len(ids),
                             recall=len(set(ids) & set(truth)) / max(1, len(truth))))

# --- shards contacted, from the query log of the worker nodes --------------------------------
c.command("SYSTEM FLUSH LOGS ON CLUSTER comp6321_cluster")
contacted = {}
for qid, hosts in c.query("""
        SELECT initial_query_id, uniqExact(hostName()) FROM clusterAllReplicas('comp6321_cluster', system.query_log)
        WHERE type = 'QueryFinish' AND is_initial_query = 0 AND initial_query_id LIKE 'e6-%'
        GROUP BY initial_query_id""").result_rows:
    contacted[qid] = hosts
for r in rows:
    r["replicas_contacted"] = contacted.get(r["query_id"], 0)

with open(out / "pruning.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
C.save_json(out / "run.json", {"args": vars(args), "environment": C.environment()})

print(f"\nfilter strategy: {args.strategy}, query condition cache: {'on' if args.condition_cache else 'off'}")
print("variant        p50 ms   p95 ms   rows read   replicas contacted   returned   recall@10")
for name in VARIANTS:
    sel = [r for r in rows if r["variant"] == name]
    print(f"{name:13s} {np.median([r['latency_ms'] for r in sel]):7.1f} {C.percentile([r['latency_ms'] for r in sel], 95):8.1f} "
          f"{np.mean([r['rows_read'] for r in sel]):11.0f} {np.mean([r['replicas_contacted'] for r in sel]):20.2f} "
          f"{np.mean([r['returned'] for r in sel]):10.1f} {np.mean([r['recall'] for r in sel]):10.3f}")
print("->", out)
