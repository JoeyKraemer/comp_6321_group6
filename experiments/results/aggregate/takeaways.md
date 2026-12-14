Confidence tags: **solid** = large effect, consistent in all 3 runs; **tentative** = visible but within run-to-run noise or based on few samples; **open** = the data cannot decide it.

**Search speed (E2, E3)**
- **Solid:** HNSW is much faster than an exact scan: about 15x for MiniLM (204 vs 13.5 ms p50) and about 31x for Qwen3 (612 vs 19.6 ms), with Recall@10 of 0.999 or higher at ef=256.
- **Tentative:** ef=64 already gives Recall@10 of 0.993 (MiniLM) and 0.995 (Qwen3) at about the same latency as ef=16, so ef=256 may be more than needed. Recall has a standard deviation of 0 across runs only because every run uses the same 200 queries and the same index; it shows the index is deterministic, not that the estimate is precise.
- **Solid:** throughput stops growing at about 2 concurrent clients (roughly 100 queries/s MiniLM, 70 Qwen3). More clients only raise latency (p95 about 580 ms and 790 ms at 32 clients). **Open:** how much of that ceiling is the load generator, since it ran on the same host as the VMs and I did not test it separately.
- **Tentative:** run-to-run noise is large for some numbers (Qwen3 exact scan p95 1,466 ± 1,167 ms; run 2 was the slow one). Use medians and say the cluster shares one physical host.

**Failover (E4)**
- **Solid:** with one worker down, one replica per shard down, or writes during an outage, queries kept returning the same top 10 as with everything up, and the write path lost no rows (replicas of each shard matched in 3 of 3 runs). Restart to HTTP-up was 14 to 16 s in every scenario.
- **Correction to my earlier wording:** it was not literally zero errors. One query failed at the instant of a graceful shutdown in run 2 (connection error, 1 of about 14,000 queries). So: failures are rare and short, not impossible.
- **Open:** roughly 2 s latency outliers recur. Some land 0.1 to 0.3 s after a kill, which fits a dead-replica detection delay of about 2 s. But about as many land seconds before any kill with almost the same size, so the same stall happens without a failure and I do not know its cause. Do not report "2 s failover time" from this data.
- **Solid:** losing both replicas of a shard makes queries fail (3,150 errors over 3 runs; the first query hangs until the client timeout). With `skip_unavailable_shards=1` the answer silently keeps only about 41 % of the true top 10, which is a correctness risk to mention.

**Filtered search and shard pruning (E6)**
- **Solid:** pruning works mechanically. With category-based sharding, a filtered query contacts 1 replica instead of 2 in all runs, and reads about 838k rows instead of about 1.5M.
- **Tentative, probably no latency gain here:** p50 was 150.0 vs 151.4 ms (pruned vs not), far smaller than the run-to-run spread (about 30 ms). A plausible reason is that all VMs share one host and the pruned query may land on the larger shard (927k vs 573k rows); I did not test that.
- **Do not credit pruning for the by_id vs by_cat gap (268 vs 151 ms).** Both contact 2 shards; the difference comes from the table layout and the filter column (a string column vs an array element), not from skipping a shard.
- **Open:** the by_id time drifted upward across consecutive runs (181, 297, 327 ms) for a reason I did not find. Compare variants within a run, not absolute values across runs.
- **Solid:** with the post-filter strategy a category-filtered query returned on average only 0.6 to 1.4 of the 10 requested rows (Recall@10 0.06 to 0.12; 1 run). The pre-filter strategy returns all 10 but costs about 150 to 270 ms instead of about 20 ms for an unfiltered search. So hybrid (filtered) vector search is roughly 10x slower than plain ANN in this setup.

**Embedding models (E5)**
- **Solid:** the two models return mostly different papers for the same question (0.28 of the top 10 shared). **Open:** which model is better. That needs the human relevance labels, which do not exist yet; nothing here says one model retrieves better. What the data does show is cost: Qwen3 needs about 2.3x the disk and 2.4x the index memory, and its query embedding takes about 41 ms vs 13 ms.
