"""Draw the figures for the report from the raw result files. PNGs go to <run>/plots/."""
import argparse
import csv
import json
import re
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import common as C

ap = argparse.ArgumentParser(); ap.add_argument("--stamp", required=True)
ap.add_argument("--only", help="write only figures whose file name starts with this prefix, e.g. e6")
args = ap.parse_args()
base = C.RESULTS / args.stamp
plots = base / "plots"; plots.mkdir(exist_ok=True)
COL = {"minilm": "#2a6f97", "qwen3": "#c1553b"}
LABEL = {"minilm": "MiniLM (384 d)", "qwen3": "Qwen3-Embedding 0.6B (1024 d)"}
plt.rcParams.update({"figure.dpi": 130, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": 0.25, "font.size": 10})


def save(fig, name):
    if args.only and not name.startswith(args.only):
        plt.close(fig); return
    fig.tight_layout(); fig.savefig(plots / name); plt.close(fig); print("wrote", plots / name)


# ---- E1: index size and build time
inv = base / "e1_inventory" / "inventory.json"
if inv.exists():
    d = json.load(open(inv))["replicas"]
    build = {}
    for arm, f in (("minilm", "load_minilm.log"), ("qwen3", "load_qwen.log")):
        p = C.RESULTS / "load" / f
        m = re.search(r"Index built in (\d+)s", p.read_text()) if p.exists() else None
        build[arm] = int(m[1]) if m else None
    fig, ax = plt.subplots(1, 3, figsize=(11, 3.4))
    for i, (key, title, div) in enumerate((("bytes_on_disk", "Table size on disk per replica (GiB)", 2**30),
                                           ("hnsw_index_bytes", "HNSW index per replica (GiB)", 2**30))):
        vals = {arm: np.mean([x[key] for x in d if x["arm"] == arm]) / div for arm in C.ARMS}
        ax[i].bar([LABEL[a].split(" (")[0] for a in vals], list(vals.values()), color=[COL[a] for a in vals])
        for j, v in enumerate(vals.values()): ax[i].text(j, v, f"{v:.2f}", ha="center", va="bottom")
        ax[i].set_title(title, fontsize=10)
    b = {a: v / 60 for a, v in build.items() if v}
    ax[2].bar([LABEL[a].split(" (")[0] for a in b], list(b.values()), color=[COL[a] for a in b])
    for j, v in enumerate(b.values()): ax[2].text(j, v, f"{v:.1f}", ha="center", va="bottom")
    ax[2].set_title("HNSW index build time (min)", fontsize=10)
    save(fig, "e1_storage_and_build.png")

# ---- E2: exact vs HNSW
f = base / "e2_retrieval" / "retrieval.csv"
if f.exists():
    rows = list(csv.DictReader(open(f)))
    for r in rows:
        r["latency_ms"] = float(r["latency_ms"]); r["recall"] = float(r["recall"])
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for arm in C.ARMS:
        pts = []
        for ef in sorted({int(r["ef"]) for r in rows if r["method"] == "hnsw" and r["arm"] == arm}):
            sel = [r for r in rows if r["arm"] == arm and r["method"] == "hnsw" and r["ef"] == str(ef)]
            pts.append((ef, np.median([r["latency_ms"] for r in sel]), np.mean([r["recall"] for r in sel])))
        ax[0].plot([p[1] for p in pts], [p[2] for p in pts], "o-", color=COL[arm], label=LABEL[arm])
        for ef, ms, rc in pts: ax[0].annotate(str(ef), (ms, rc), textcoords="offset points", xytext=(4, -10), fontsize=7)
        ex = [r["latency_ms"] for r in rows if r["arm"] == arm and r["method"] == "exact"]
        ax[0].scatter([np.median(ex)], [1.0], marker="s", color=COL[arm], s=60, zorder=5)
        ax[0].annotate("exact", (np.median(ex), 1.0), textcoords="offset points", xytext=(-26, 6), fontsize=8)
    ax[0].set_xscale("log"); ax[0].set_xlabel("p50 latency (ms, log scale)"); ax[0].set_ylabel("Recall@10 vs exact scan")
    ax[0].set_title("HNSW: recall vs latency (labels = candidate list size ef)", fontsize=10); ax[0].legend()
    data, labels, colors = [], [], []
    for arm in C.ARMS:
        for method, ef in (("exact", ""), ("hnsw", "256")):
            data.append([r["latency_ms"] for r in rows if r["arm"] == arm and r["method"] == method and r["ef"] == ef])
            labels.append(f"{arm}\n{'exact' if method == 'exact' else 'HNSW ef=256'}"); colors.append(COL[arm])
    bp = ax[1].boxplot(data, tick_labels=labels, patch_artist=True, showfliers=False)
    for patch, col in zip(bp["boxes"], colors): patch.set_facecolor(col); patch.set_alpha(0.6)
    ax[1].set_yscale("log"); ax[1].set_ylabel("latency (ms, log scale)"); ax[1].set_title("Query latency, 1.5M papers, 4 workers", fontsize=10)
    save(fig, "e2_recall_latency.png")

# ---- E3: concurrency
f = base / "e3_concurrency" / "concurrency.csv"
if f.exists():
    rows = list(csv.DictReader(open(f)))
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    for arm in C.ARMS:
        s = [r for r in rows if r["arm"] == arm]
        n = [int(r["clients"]) for r in s]
        ax[0].plot(n, [float(r["qps"]) for r in s], "o-", color=COL[arm], label=LABEL[arm])
        ax[1].plot(n, [float(r["p95_ms"]) for r in s], "o-", color=COL[arm], label=f"{arm} p95")
        ax[1].plot(n, [float(r["p50_ms"]) for r in s], "o--", color=COL[arm], alpha=0.5, label=f"{arm} p50")
    ax[0].set_xlabel("concurrent clients"); ax[0].set_ylabel("queries / second"); ax[0].set_xscale("log", base=2); ax[0].legend()
    ax[1].set_xlabel("concurrent clients"); ax[1].set_ylabel("latency (ms)"); ax[1].set_xscale("log", base=2); ax[1].legend(fontsize=8)
    ax[0].set_title("Throughput", fontsize=10); ax[1].set_title("Latency under load", fontsize=10)
    save(fig, "e3_concurrency.png")

# ---- E4: failover timelines
fo = base / "e4_failover"
files = sorted(fo.glob("*.json")) if fo.exists() else []
files = [p for p in files if p.name != "run.json"]
if files:
    order = ["baseline", "graceful_one_worker", "hard_one_worker", "one_replica_per_shard", "write_path_one_worker", "whole_shard_down"]
    files.sort(key=lambda p: order.index(p.stem) if p.stem in order else 99)
    n = len(files); cols = 2; rowsn = (n + 1) // 2
    fig, axs = plt.subplots(rowsn, cols, figsize=(12, 3.1 * rowsn), squeeze=False)
    rec = []
    for ax, p in zip(axs.flat, files):
        d = json.load(open(p)); mk = d["markers"]; s = d["samples"]
        for arm in C.ARMS:
            ok = [x for x in s if x["arm"] == arm and x["ok"]]
            ax.scatter([x["t"] for x in ok], [x["ms"] for x in ok], s=6, color=COL[arm], alpha=0.7, label=arm)
        bad = [x for x in s if not x["ok"]]
        if bad: ax.scatter([x["t"] for x in bad], [max(x["ms"], 1) for x in bad], marker="x", color="black", s=22, label="error", zorder=5)
        if "t_kill" in mk:
            ax.axvspan(mk["t_kill"], mk["t_restart_cmd"], color="#cccccc", alpha=0.5, lw=0)
            for key, ls in (("t_restart_cmd", "-"), ("t_http_up", "--"), ("t_synced", ":")):
                ax.axvline(mk[key], color="#333333", ls=ls, lw=0.9)
        ax.set_yscale("log"); ax.set_title(f"{p.stem}  ({len(bad)} errors / {len(s)} queries)", fontsize=9)
        ax.set_xlabel("seconds"); ax.set_ylabel("latency (ms)")
    for ax in list(axs.flat)[n:]: ax.axis("off")
    axs.flat[0].legend(fontsize=7, loc="upper right")
    fig.suptitle("Failover: grey = worker(s) down; solid/dashed/dotted lines = restart command / HTTP up / replicas in sync", fontsize=9)
    save(fig, "e4_failover_timelines.png")
    # recovery times
    names, up, sy, unr = [], [], [], []
    for p in files:
        mk = json.load(open(p))["markers"]
        if "t_kill" in mk:
            names.append(p.stem); unr.append(mk["t_unreachable"] - mk["t_kill"])
            up.append(mk["t_http_up"] - mk["t_restart_cmd"]); sy.append(mk["t_synced"] - mk["t_restart_cmd"])
    if names:
        fig, ax = plt.subplots(figsize=(9, 3.4)); x = np.arange(len(names)); w = 0.27
        ax.bar(x - w, unr, w, label="failure -> node unreachable"); ax.bar(x, up, w, label="restart -> HTTP up"); ax.bar(x + w, sy, w, label="restart -> replicas in sync")
        ax.set_xticks(x); ax.set_xticklabels(names, rotation=15, ha="right", fontsize=8); ax.set_ylabel("seconds"); ax.legend(fontsize=8)
        save(fig, "e4_recovery_times.png")

# ---- E5: model overlap
f = base / "e5_questions" / "question_runs.json"
if f.exists():
    runs = json.load(open(f))
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    ax[0].hist([r["overlap_at_k"] for r in runs], bins=np.arange(-0.05, 1.15, 0.1), color="#777777")
    ax[0].set_xlabel("papers shared in the two top-10 lists"); ax[0].set_ylabel("questions")
    ax[0].set_title("MiniLM vs Qwen3 agreement per question", fontsize=10)
    for arm in C.ARMS:
        ax[1].hist([r[arm]["search_ms"] for r in runs], bins=20, alpha=0.6, color=COL[arm], label=f"{arm} search")
    ax[1].set_xlabel("search latency (ms)"); ax[1].legend(); ax[1].set_title("Question search latency (embedding excluded)", fontsize=10)
    save(fig, "e5_model_agreement.png")


# ---- E6: shard pruning
def e6_rows(name):
    f = base / name / "pruning.csv"
    if not f.exists():
        return None
    rows = list(csv.DictReader(open(f)))
    for r in rows:
        for k in ("latency_ms", "rows_read", "returned", "recall", "replicas_contacted"):
            r[k] = float(r[k])
    return rows


E6_VARIANTS = ("by_id", "by_cat_all", "by_cat_prune")
E6_LABEL = {"by_id": "by id\n(cannot prune)", "by_cat_all": "by category\npruning off",
            "by_cat_prune": "by category\npruning on"}
E6_COL = {"by_id": "#9a9a9a", "by_cat_all": "#2a6f97", "by_cat_prune": "#c1553b"}


def e6_mean(rows, variant, key, shard=None):
    v = [r[key] for r in rows if r["variant"] == variant and (shard is None or r["owner_shard"] == shard)]
    return float(np.mean(v)) if v else float("nan")


def e6_med(rows, variant, key, shard=None):
    v = [r[key] for r in rows if r["variant"] == variant and (shard is None or r["owner_shard"] == shard)]
    return float(np.median(v)) if v else float("nan")


pre = e6_rows("e6_pruning_prefilter")
if pre:
    # work done and latency, with the shard count made visible
    fig, ax = plt.subplots(1, 3, figsize=(12, 3.8))
    xs = np.arange(len(E6_VARIANTS))
    rr = [e6_mean(pre, v, "rows_read") / 1e6 for v in E6_VARIANTS]
    ax[0].bar(xs, rr, color=[E6_COL[v] for v in E6_VARIANTS])
    for i, v in enumerate(rr):
        ax[0].text(i, v, f"{v:.2f} M", ha="center", va="bottom")
    ax[0].set_title("Rows read per query (millions)", fontsize=10)
    ax[0].set_ylim(0, max(rr) * 1.18)
    rc = [e6_mean(pre, v, "replicas_contacted") for v in E6_VARIANTS]
    ax[1].bar(xs, rc, color=[E6_COL[v] for v in E6_VARIANTS])
    for i, v in enumerate(rc):
        ax[1].text(i, v, f"{v:.0f}", ha="center", va="bottom")
    ax[1].set_title("Shards contacted per query", fontsize=10)
    ax[1].set_ylim(0, 2.6)
    w = 0.38
    p50 = [e6_med(pre, v, "latency_ms") for v in E6_VARIANTS]
    p95 = [C.percentile([r["latency_ms"] for r in pre if r["variant"] == v], 95) for v in E6_VARIANTS]
    ax[2].bar(xs - w / 2, p50, w, color=[E6_COL[v] for v in E6_VARIANTS], label="p50")
    ax[2].bar(xs + w / 2, p95, w, color=[E6_COL[v] for v in E6_VARIANTS], alpha=0.45, label="p95")
    for i, (a, b) in enumerate(zip(p50, p95)):
        ax[2].text(i - w / 2, a, f"{a:.0f}", ha="center", va="bottom", fontsize=8)
        ax[2].text(i + w / 2, b, f"{b:.0f}", ha="center", va="bottom", fontsize=8)
    ax[2].set_title("Latency (ms): solid = p50, faded = p95", fontsize=10)
    for a in ax:
        a.set_xticks(xs); a.set_xticklabels([E6_LABEL[v] for v in E6_VARIANTS], fontsize=8)
    fig.suptitle("Shard pruning: category-filtered vector search, 1.5M papers, prefilter, condition cache off",
                 fontsize=10)
    save(fig, "e6_pruning_overview.png")

    # latency by which shard owns the category (shows the skew)
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    shards = sorted({r["owner_shard"] for r in pre})
    xs = np.arange(len(shards)); w = 0.36
    for j, v in enumerate(("by_cat_all", "by_cat_prune")):
        vals = [e6_med(pre, v, "latency_ms", s) for s in shards]
        ax.bar(xs + (j - 0.5) * w, vals, w, color=E6_COL[v], label=E6_LABEL[v].replace("\n", " "))
        for i, val in enumerate(vals):
            ax.text(xs[i] + (j - 0.5) * w, val, f"{val:.0f}", ha="center", va="bottom", fontsize=8)
    cats = json.load(open(base / "e6_pruning_prefilter" / "categories.json"))
    size = {str(s): n for s, n in cats["shard_sizes"]}
    ax.set_xticks(xs)
    ax.set_xticklabels([f"category on shard {s}\n({int(size[str(s)]):,} rows)" for s in shards])
    ax.set_ylabel("p50 latency (ms)"); ax.legend(frameon=False, fontsize=8)
    ax.set_title("Pruning saves work, not latency: the owning shard sets the pace", fontsize=10)
    save(fig, "e6_latency_by_owner_shard.png")

# the skew the category key creates
inv = base / "e1_inventory" / "inventory.json"
cf = base / "e6_pruning_prefilter" / "categories.json"
if inv.exists() and cf.exists():
    by_id = {}
    for x in json.load(open(inv))["replicas"]:
        if x["arm"] == "minilm":
            by_id[x["shard"]] = x["rows"]
    by_cat = {int(s): n for s, n in json.load(open(cf))["shard_sizes"]}
    fig, ax = plt.subplots(figsize=(6, 3.8))
    xs = np.arange(2); w = 0.36
    for j, (lab, d, c) in enumerate((("hash of id", by_id, "#9a9a9a"), ("hash of primary category", by_cat, "#c1553b"))):
        vals = [d[1] / 1e3, d[2] / 1e3]
        ax.bar(xs + (j - 0.5) * w, vals, w, color=c, label=lab)
        tot = sum(vals)
        for i, v in enumerate(vals):
            ax.text(xs[i] + (j - 0.5) * w, v, f"{v:,.0f}k\n{100 * v / tot:.0f}%", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(xs); ax.set_xticklabels(["shard 1", "shard 2"]); ax.set_ylabel("rows (thousands)")
    ax.set_ylim(0, 1100); ax.legend(frameon=False, fontsize=8, loc="upper right")
    ax.set_title("Cost of pruning: the category key skews the shards", fontsize=10)
    save(fig, "e6_shard_skew.png")

# the filtered-HNSW default silently returns too few rows
post = e6_rows("e6_pruning_postfilter")
if pre and post:
    fig, ax = plt.subplots(1, 2, figsize=(9.5, 3.8))
    xs = np.arange(len(E6_VARIANTS)); w = 0.36
    for j, (lab, rows, c) in enumerate((("postfilter (25.8 default)", post, "#b5483a"), ("prefilter (what the agent uses)", pre, "#3d8361"))):
        ret = [e6_mean(rows, v, "returned") for v in E6_VARIANTS]
        rec = [e6_mean(rows, v, "recall") for v in E6_VARIANTS]
        ax[0].bar(xs + (j - 0.5) * w, ret, w, color=c, label=lab)
        ax[1].bar(xs + (j - 0.5) * w, rec, w, color=c, label=lab)
        for i in range(len(xs)):
            ax[0].text(xs[i] + (j - 0.5) * w, ret[i], f"{ret[i]:.1f}", ha="center", va="bottom", fontsize=8)
            ax[1].text(xs[i] + (j - 0.5) * w, rec[i], f"{rec[i]:.2f}", ha="center", va="bottom", fontsize=8)
    ax[0].set_title("Rows returned (of k = 10)", fontsize=10); ax[0].set_ylim(0, 12)
    ax[1].set_title("Recall@10 vs exact scan in the same category", fontsize=10); ax[1].set_ylim(0, 1.15)
    for a in ax:
        a.set_xticks(xs); a.set_xticklabels([E6_LABEL[v] for v in E6_VARIANTS], fontsize=7)
    ax[0].legend(frameon=False, fontsize=8, loc="center left")
    fig.suptitle("Filtered HNSW search: the default silently returns too few papers", fontsize=10)
    save(fig, "e6_filter_strategy.png")

# the query condition cache hides the cost of not pruning
on = e6_rows("e6_pruning_prefilter_ccache_on")
if pre and on:
    fig, ax = plt.subplots(1, 2, figsize=(9.5, 3.8))
    xs = np.arange(2); w = 0.36
    for k, (key, title, div, fmt) in enumerate((("rows_read", "Rows read per query (millions)", 1e6, "{:.2f}"),
                                                ("latency_ms", "p50 latency (ms)", 1, "{:.0f}"))):
        for j, (lab, rows, c) in enumerate((("cache off", pre, "#2a6f97"), ("cache on (ClickHouse default)", on, "#d9a441"))):
            vals = [(e6_mean if key == "rows_read" else e6_med)(rows, v, key) / div for v in ("by_cat_all", "by_cat_prune")]
            ax[k].bar(xs + (j - 0.5) * w, vals, w, color=c, label=lab)
            for i, v in enumerate(vals):
                ax[k].text(xs[i] + (j - 0.5) * w, v, fmt.format(v), ha="center", va="bottom", fontsize=8)
        ax[k].set_xticks(xs); ax[k].set_xticklabels(["pruning off", "pruning on"]); ax[k].set_title(title, fontsize=10)
    ax[0].legend(frameon=False, fontsize=8)
    fig.suptitle("Query condition cache: repeated filters make the un-pruned query look cheaper than it is", fontsize=10)
    save(fig, "e6_condition_cache.png")
