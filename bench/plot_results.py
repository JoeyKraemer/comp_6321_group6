"""Plots for the report from bench/results/*.csv.

Usage:
    python bench/plot_results.py                 # latest run per configuration
    python bench/plot_results.py --label bf16    # main runs for the scaling plots

Writes PNG files to bench/results/plots/.
"""

import argparse
import csv
import os
from collections import defaultdict

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

EXACT_COLOR, HNSW_COLOR, IDEAL_COLOR = "#4C72B0", "#DD8452", "#999999"


def read(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def latest(rows, key_fields):
    """Keep the most recent row for each configuration."""
    best = {}
    for r in rows:
        key = tuple(r[k] for k in key_fields)
        if key not in best or r["timestamp"] >= best[key]["timestamp"]:
            best[key] = r
    return list(best.values())


def save(fig, out, name):
    path = os.path.join(out, name)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
    print("wrote", path)


def plot_latency_vs_shards(lat, out, ef):
    fig, ax = plt.subplots(figsize=(6, 4))
    for method, color, ef_value in (("exact", EXACT_COLOR, ""), ("hnsw", HNSW_COLOR, ef)):
        for cache, style in (("warm", "-o"), ("cold", "--s")):
            pts = sorted((int(r["shards"]), float(r["p50_ms"])) for r in lat
                         if r["method"] == method and r["cache"] == cache
                         and r["ef_search"] == ef_value)
            if pts:
                ax.plot(*zip(*pts), style, color=color, label=f"{method} ({cache})")
    ax.set_xlabel("shards")
    ax.set_ylabel("median query latency (ms)")
    ax.set_xticks([1, 2, 3])
    ax.set_title("Query latency vs number of shards")
    ax.grid(alpha=0.3)
    ax.legend()
    save(fig, out, "latency_vs_shards.png")


def plot_speedup(lat, out, ef):
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot([1, 2, 3], [1, 2, 3], ":", color=IDEAL_COLOR, label="ideal (linear)")
    for method, color, ef_value in (("exact", EXACT_COLOR, ""), ("hnsw", HNSW_COLOR, ef)):
        pts = {int(r["shards"]): float(r["p50_ms"]) for r in lat
               if r["method"] == method and r["cache"] == "warm" and r["ef_search"] == ef_value}
        if 1 in pts:
            xs = sorted(pts)
            ax.plot(xs, [pts[1] / pts[x] for x in xs], "-o", color=color, label=method)
    ax.set_xlabel("shards")
    ax.set_ylabel("speedup over 1 shard (warm, median)")
    ax.set_xticks([1, 2, 3])
    ax.set_title("Scaling: speedup vs shards")
    ax.grid(alpha=0.3)
    ax.legend()
    save(fig, out, "speedup_vs_shards.png")


def plot_throughput(thr, out):
    if not thr:
        return
    max_clients = max(int(r["clients"]) for r in thr)
    fig, ax = plt.subplots(figsize=(6, 4))
    for method, color in (("exact", EXACT_COLOR), ("hnsw", HNSW_COLOR)):
        pts = sorted((int(r["shards"]), float(r["qps"])) for r in thr
                     if r["method"] == method and int(r["clients"]) == max_clients)
        if pts:
            ax.plot(*zip(*pts), "-o", color=color, label=method)
    ax.set_xlabel("shards")
    ax.set_ylabel(f"queries per second ({max_clients} clients)")
    ax.set_xticks([1, 2, 3])
    ax.set_title("Throughput vs number of shards")
    ax.grid(alpha=0.3)
    ax.legend()
    save(fig, out, "throughput_vs_shards.png")


def plot_recall_vs_latency(lat, out):
    fig, ax = plt.subplots(figsize=(6, 4))
    markers = {"1": "o", "2": "s", "3": "^"}
    shard_counts = sorted({r["shards"] for r in lat})
    for shards in shard_counts:
        pts = sorted(((float(r["p50_ms"]), float(r["recall_at_k"]), r["ef_search"]) for r in lat
                      if r["shards"] == shards and r["method"] == "hnsw" and r["cache"] == "warm"),
                     key=lambda p: int(p[2]))
        if not pts:
            continue
        ax.plot([p[0] for p in pts], [p[1] for p in pts], "-" + markers.get(shards, "o"),
                label=f"HNSW, {shards} shard(s)")
        if shards == shard_counts[-1]:  # label ef once; the series sit on top of each other
            for i, (x, y, ef) in enumerate(pts):  # alternate sides so close points stay readable
                ax.annotate(f"ef={ef}", (x, y), textcoords="offset points", fontsize=7,
                            xytext=(6, -3) if i % 2 == 0 else (-8, -3), ha="left" if i % 2 == 0 else "right")
        exact = [float(r["p50_ms"]) for r in lat if r["shards"] == shards
                 and r["method"] == "exact" and r["cache"] == "warm"]
        if exact:
            ax.plot(exact[0], 1.0, "x", color=EXACT_COLOR, markersize=9)
    ax.plot([], [], "x", color=EXACT_COLOR, label="exact scan (recall 1.0)")
    ax.set_xscale("log")  # HNSW (~25 ms) and the exact scan (~800 ms) are 30x apart
    ticks = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000]
    lo, hi = ax.get_xlim()
    ax.set_xticks([t for t in ticks if lo <= t <= hi], minor=False)
    ax.set_xticks([], minor=True)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.set_xlabel("median query latency (ms, warm, log scale)")
    ax.set_ylabel("recall@k")
    ax.set_title("HNSW recall vs latency (ef_search sweep)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    save(fig, out, "recall_vs_latency.png")


def plot_warm_cold(lat, out, ef):
    shards = sorted({int(r["shards"]) for r in lat})
    fig, ax = plt.subplots(figsize=(7, 4))
    width = 0.2
    bars = [("exact", "", "warm"), ("exact", "", "cold"), ("hnsw", ef, "warm"), ("hnsw", ef, "cold")]
    colors = [EXACT_COLOR, "#A1B9DA", HNSW_COLOR, "#EDB896"]
    for i, ((method, ef_value, cache), color) in enumerate(zip(bars, colors)):
        vals = []
        for s in shards:
            v = [float(r["p50_ms"]) for r in lat if int(r["shards"]) == s and r["method"] == method
                 and r["cache"] == cache and r["ef_search"] == ef_value]
            vals.append(v[0] if v else 0)
        ax.bar([s + (i - 1.5) * width for s in shards], vals, width, color=color,
               label=f"{method} {cache}")
    ax.set_xlabel("shards")
    ax.set_ylabel("median latency (ms)")
    ax.set_xticks(shards)
    ax.set_title("Warm vs cold cache")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3, axis="y")
    save(fig, out, "warm_vs_cold.png")


def plot_load(load, out):
    rows = latest([r for r in load if r["insert_s"]], ["shards"])
    if not rows:
        return
    rows.sort(key=lambda r: int(r["shards"]))
    fig, ax = plt.subplots(figsize=(6, 4))
    xs = [int(r["shards"]) for r in rows]
    for field, label, color in (("insert_s", "insert", EXACT_COLOR),
                                ("merge_s", "merge", "#55A868"),
                                ("index_build_s", "HNSW build", HNSW_COLOR)):
        ax.plot(xs, [float(r[field]) for r in rows], "-o", color=color, label=label)
    ax.set_xlabel("shards")
    ax.set_ylabel("seconds")
    ax.set_xticks(xs)
    ax.set_title("Load and index build time vs shards")
    ax.grid(alpha=0.3)
    ax.legend()
    save(fig, out, "load_vs_shards.png")


def plot_quantization(load, lat, out, ef):
    sizes = latest([r for r in load], ["shards", "quantization"])
    shard = max((int(r["shards"]) for r in sizes), default=None)
    if shard is None:
        return
    quants = [q for q in ("f32", "f16", "bf16", "i8")
              if any(r["quantization"] == q and int(r["shards"]) == shard for r in sizes)]
    if len(quants) < 2:
        return
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.8))
    size = [next(float(r["index_mib"]) for r in sizes
                 if r["quantization"] == q and int(r["shards"]) == shard) for q in quants]
    a1.bar(quants, size, color=HNSW_COLOR)
    a1.set_ylabel("index size, all shards (MiB)")
    a1.set_title(f"HNSW index size ({shard} shards)")
    rec, ms = [], []
    for q in quants:
        r = [x for x in lat if x["label"] == q and int(x["shards"]) == shard
             and x["method"] == "hnsw" and x["cache"] == "warm" and x["ef_search"] == ef]
        rec.append(float(r[0]["recall_at_k"]) if r else 0)
        ms.append(float(r[0]["p50_ms"]) if r else 0)
    a2.bar(quants, rec, color=HNSW_COLOR)
    a2.set_ylim(min(rec + [1]) - 0.05, 1.01)
    a2.set_ylabel("recall@k")
    a2.set_title(f"Recall (ef={ef})")
    for x, (r, m) in enumerate(zip(rec, ms)):
        a2.annotate(f"{r:.3f}\n{m:.0f} ms",(x, r), textcoords="offset points", xytext=(0, -24),
                    ha="center", fontsize=8, color="white")
    save(fig, out, "quantization.png")


def plot_versions(lat_all, out, ef, labels=(("bf16-25.3", "ClickHouse 25.3"), ("bf16", "ClickHouse 25.8"))):
    """Warm HNSW latency per shard count on each server version (25.3 has no index cache)."""
    series = []
    for label, name in labels:
        pts = sorted((int(r["shards"]), float(r["p50_ms"])) for r in lat_all
                     if r["label"] == label and r["method"] == "hnsw" and r["cache"] == "warm"
                     and r["ef_search"] == ef)
        if pts:
            series.append((name, pts))
    if len(series) < 2:
        return
    fig, ax = plt.subplots(figsize=(6, 4))
    exact = sorted((int(r["shards"]), float(r["p50_ms"])) for r in lat_all
                   if r["label"] == labels[-1][0] and r["method"] == "exact" and r["cache"] == "warm")
    for name, pts in series:
        ax.plot([p[0] for p in pts], [p[1] for p in pts], "-o", label=f"HNSW, {name}")
    if exact:
        ax.plot([p[0] for p in exact], [p[1] for p in exact], "--x", color=EXACT_COLOR,
                label="exact scan")
    ax.set_yscale("log")
    ax.set_xticks(sorted({p[0] for _, pts in series for p in pts}))
    ax.set_xlabel("shards")
    ax.set_ylabel("median query latency (ms, warm, log scale)")
    ax.set_title(f"HNSW latency by server version (ef={ef})")
    ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize=8)
    save(fig, out, "version_25_3_vs_25_8.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--results", default="bench/results")
    parser.add_argument("--label", default="bf16", help="run label used for the scaling plots")
    parser.add_argument("--ef", default="256", help="ef_search shown in the scaling plots")
    args = parser.parse_args()

    out = os.path.join(args.results, "plots")
    os.makedirs(out, exist_ok=True)
    lat_all = read(os.path.join(args.results, "latency.csv"))
    lat_all = latest(lat_all, ["label", "shards", "method", "ef_search", "cache"])
    lat = [r for r in lat_all if r["label"] == args.label]
    thr = latest([r for r in read(os.path.join(args.results, "throughput.csv"))
                  if r["label"] == args.label], ["shards", "method", "clients"])
    load = read(os.path.join(args.results, "load.csv"))

    if lat:
        plot_latency_vs_shards(lat, out, args.ef)
        plot_speedup(lat, out, args.ef)
        plot_recall_vs_latency(lat, out)
        plot_warm_cold(lat, out, args.ef)
    plot_throughput(thr, out)
    plot_load(load, out)
    plot_quantization(load, lat_all, out, args.ef)
    plot_versions(lat_all, out, args.ef)


if __name__ == "__main__":
    main()
