# Manual steps for every experiment

The scripts in this folder automate these steps. This file gives the same steps by hand, so you can run, check or demonstrate any experiment without the scripts. Every number the scripts report comes from the commands below.

All commands run on the Fedora host from the repository root unless stated otherwise.

## 0. Prerequisites

```bash
# Demo password (same on all VMs); never commit a real one
export CLICKHOUSE_PASSWORD=$(grep ^CLICKHOUSE_PASSWORD= docker/environmentals/ch-worker-1.env | cut -d= -f2-)
export SSHPASS=root                      # VM root password, only needed for scripts/vm-docker.sh
export CH=192.168.122.150                # coordinator (keeper VM), the only entry point

# A small helper for ad-hoc SQL over HTTP
q() { curl -s --user "default:$CLICKHOUSE_PASSWORD" "http://${2:-$CH}:8123/" --data-binary "$1"; }

python3 -m venv experiments/.venv && experiments/.venv/bin/pip install -r experiments/requirements.txt
```

Machines:

| Name | Address | Role |
|---|---|---|
| `ch-worker1` | 192.168.122.19 | shard 1, replica 1 |
| `ch-worker2` | 192.168.122.130 | shard 1, replica 2 |
| `ch-worker3` | 192.168.122.220 | shard 2, replica 1 |
| `ch-worker4` | 192.168.122.184 | shard 2, replica 2 |
| `ch-keeper` | 192.168.122.150 | Keeper plus data-less coordinator |

Record the configuration first, because every latency number depends on it:

```bash
for d in ch-worker1 ch-worker2 ch-worker3 ch-worker4 ch-keeper; do echo "== $d"; virsh -c qemu:///system dominfo $d | grep -E "CPU\(s\)|Max memory"; done
grep -E "WORKER_CPUS|WORKER_MEMORY" docker/environmentals/ch-worker-1.env
q "SELECT version()"
git rev-parse --short HEAD
```

## 1. Start the system

```bash
for d in ch-keeper ch-worker1 ch-worker2 ch-worker3 ch-worker4; do virsh -c qemu:///system start $d; done
# Containers have restart: unless-stopped and normally come back by themselves. If one does not:
sshpass -e scripts/vm-docker.sh start keeper        # then worker-1 .. worker-4, one target per call
```

Check that all five answer and the cluster layout is right:

```bash
for ip in 150 19 130 220 184; do echo -n "$ip: "; q "SELECT version()" 192.168.122.$ip; done
q "SELECT shard_num, replica_num, host_address FROM system.clusters WHERE cluster='comp6321_cluster' ORDER BY 1,2"
q "SELECT count() FROM arxiv_minilm.papers"; q "SELECT count() FROM arxiv_qwen3.papers"      # both 1500000
```

**Warm the indexes.** After any restart the first search on each replica loads its HNSW graph (seconds). Run a few searches per arm before measuring (see step 3, one query repeated 3 times on each arm is enough for a manual run).

## 2. E1: inventory (what is loaded where)

On each worker (change the address), per arm (database):

```bash
for ip in 19 130 220 184; do for db in arxiv_minilm arxiv_qwen3; do
  echo "== 192.168.122.$ip $db"
  q "SELECT sum(rows) AS rows, count() AS parts, formatReadableSize(sum(bytes_on_disk)) AS disk
     FROM system.parts WHERE active AND database='$db' AND table='papers_local' FORMAT TSV" 192.168.122.$ip
  q "SELECT formatReadableSize(sum(data_compressed_bytes)) AS hnsw_index
     FROM system.data_skipping_indices WHERE database='$db' AND table='papers_local' FORMAT TSV" 192.168.122.$ip
  q "SELECT is_readonly, absolute_delay, queue_size FROM system.replicas
     WHERE database='$db' AND table='papers_local' FORMAT TSV" 192.168.122.$ip
done; done
```

Expected: about 750k rows per worker, `is_readonly 0`, `absolute_delay 0`, `queue_size 0`. Index size per replica was 642 MiB (MiniLM) and 1,569 MiB (Qwen3) in the original load.

Index build time is not in the tables. It was printed by the loader (`Index built in ...s`) and is kept in `experiments/results/load/`. To measure it again, rebuild the index on one worker (takes about 15 to 19 minutes and blocks that replica's searches):

```bash
q "ALTER TABLE arxiv_minilm.papers_local DROP INDEX IF EXISTS vec_idx" 192.168.122.19
q "ALTER TABLE arxiv_minilm.papers_local ADD INDEX vec_idx embedding TYPE vector_similarity('hnsw','cosineDistance',384,'bf16',32,128) GRANULARITY 100000000" 192.168.122.19
time q "ALTER TABLE arxiv_minilm.papers_local MATERIALIZE INDEX vec_idx SETTINGS mutations_sync=2" 192.168.122.19
```

(The `TYPE` string is the ClickHouse 25.8 form built by `index_type()` in `scripts/load_embedded.py`; use `1024` instead of `384` for Qwen3. Run this on one replica only, and only if you accept that replica being slow meanwhile. The loader itself runs these statements `ON CLUSTER` and then materializes on every replica in parallel.)

## 3. E2: exact scan vs HNSW, per embedding model

Goal: latency and Recall@10 of HNSW against the exact scan, for each model.

1. Take a query vector. The held-out query papers (1,000, not in the corpus) are in `.embeddings/embedding_ab_1_5m/<run>/queries/*.parquet` (`all-minilm_practical`, `qwen3_practical`). For a quick manual try, use the embedding of any stored paper as the query (it will find itself first):

   ```bash
   q "SELECT arxiv_id, title FROM arxiv_minilm.papers WHERE arxiv_id = '1806.09823' FORMAT TSV"
   ```

2. Exact scan (ground truth), through the coordinator. Disable the vector index and make sure all shards are queried over the network:

   ```bash
   q "WITH (SELECT embedding FROM arxiv_minilm.papers WHERE arxiv_id='1806.09823') AS qv
      SELECT arxiv_id, cosineDistance(embedding, qv) AS d FROM arxiv_minilm.papers
      ORDER BY d LIMIT 10
      SETTINGS prefer_localhost_replica=0, query_plan_try_use_vector_search=0 FORMAT TSV"
   ```

3. HNSW (the index is used by default). Sweep the candidate list size `ef` (16, 32, 64, 128, 256, 512):

   ```bash
   q "WITH (SELECT embedding FROM arxiv_minilm.papers WHERE arxiv_id='1806.09823') AS qv
      SELECT arxiv_id, cosineDistance(embedding, qv) AS d FROM arxiv_minilm.papers
      ORDER BY d LIMIT 10
      SETTINGS prefer_localhost_replica=0, hnsw_candidate_list_size_for_search=256 FORMAT TSV"
   ```

4. Time it with `FORMAT Null` and `time`, or read `query_duration_ms` and `read_rows` afterwards:

   ```bash
   q "SYSTEM FLUSH LOGS"
   q "SELECT query_duration_ms, read_rows FROM system.query_log WHERE type='QueryFinish' AND query LIKE '%cosineDistance%' ORDER BY event_time DESC LIMIT 5 FORMAT TSV"
   ```

   Run each setting several times and over many different query vectors, then report p50 and p95. Do the cold start separately: `SYSTEM DROP VECTOR SIMILARITY INDEX CACHE` on a worker, then time the first query.

5. **Recall@10** for one query = (number of HNSW IDs that also appear in the exact top 10) / 10. Average it over queries. Repeat for the other model (`arxiv_qwen3`, with its own query vector of 1,024 dimensions).

6. Compare the models: for the same query paper, how many of the 10 IDs do MiniLM and Qwen3 share (overlap@10)?

Automated version: `experiments/.venv/bin/python experiments/e2_retrieval.py --stamp run1 --queries 200`.

## 4. E3: concurrency

Use `clickhouse-benchmark` inside a worker container (it is part of the ClickHouse image). Run against the coordinator:

```bash
ssh root@192.168.122.19        # then run the next command on that VM
docker exec -i clickhouse-1 clickhouse-benchmark --host 192.168.122.150 --user default --password "$CLICKHOUSE_PASSWORD" \
  --concurrency 8 --timelimit 20 --randomize 0 <<'SQL'
SELECT arxiv_id FROM arxiv_minilm.papers ORDER BY cosineDistance(embedding, (SELECT embedding FROM arxiv_minilm.papers WHERE arxiv_id='1806.09823')) LIMIT 10 SETTINGS prefer_localhost_replica=0, hnsw_candidate_list_size_for_search=256
SQL
```

Repeat with concurrency 1, 2, 4, 8, 16, 32 and note QPS and the 50/95/99 percentile lines it prints. (The script uses 200 different query vectors, which is closer to real use than one repeated query; the manual form is a sanity check.)

Automated version: `experiments/.venv/bin/python experiments/e3_concurrency.py --stamp run1`.

## 5. E4: failover

Keep a query loop running in a second terminal and watch it while you break things:

```bash
# Terminal A: one search per second through the coordinator, with timestamp, status and latency
while true; do
  s=$(date +%s.%N)
  out=$(q "SELECT count() FROM (SELECT arxiv_id FROM arxiv_qwen3.papers
           ORDER BY cosineDistance(embedding,(SELECT embedding FROM arxiv_qwen3.papers WHERE arxiv_id='1806.09823')) LIMIT 10)
           SETTINGS prefer_localhost_replica=0" 2>&1)
  echo "$(date +%T) $(echo "$(date +%s.%N) - $s" | bc) s  -> ${out:0:80}"; sleep 1; done
```

Scenarios (each one: let the loop run 15 s, do the action, keep it down 40 s, restore, wait for sync, let the loop run 15 s more). Always warm the indexes and wait for all replicas to be in sync before the next scenario.

| # | Scenario | Action | Expected |
|---|---|---|---|
| 0 | Baseline | nothing | all queries succeed, 10 results |
| 1 | Graceful, one worker | `virsh -c qemu:///system shutdown ch-worker1` | no errors; results unchanged |
| 2 | Hard power cut, one worker | `virsh -c qemu:///system destroy ch-worker3` | at most a short latency spike while the dead replica is detected |
| 3 | One replica in each shard | `destroy ch-worker2` and `destroy ch-worker4` | no errors |
| 4 | Write path, one worker down | see below | writes accepted; the returning replica catches up |
| 5 | Whole shard down | `destroy ch-worker1` and `destroy ch-worker2` | queries fail; with `skip_unavailable_shards=1` only the surviving shard answers (about half the true top 10) |

Restore a VM and watch it return:

```bash
virsh -c qemu:///system start ch-worker3
until q "SELECT 1" 192.168.122.220 2>/dev/null | grep -q 1; do sleep 1; done; echo "http up at $(date +%T)"
until [ "$(q "SELECT max(is_readonly)+max(absolute_delay)+sum(queue_size) FROM system.replicas WHERE database IN ('arxiv_minilm','arxiv_qwen3')" 192.168.122.220)" = "0" ]; do sleep 1; done; echo "synced at $(date +%T)"
```

Note the times: action, node unreachable, restart command, HTTP up, replicas synced. The first queries on a restarted replica load its HNSW graph and are slow (seconds); that is part of the recovery cost.

**Write path (scenario 4).** Create a small replicated table while everything is up, then insert through the coordinator while a worker is down:

```bash
q "CREATE DATABASE IF NOT EXISTS failover_test ON CLUSTER comp6321_cluster"
q "CREATE TABLE failover_test.events_local ON CLUSTER comp6321_cluster (id UInt64, payload String)
   ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/failover_test/events_local','{replica}') ORDER BY id"
q "CREATE TABLE failover_test.events ON CLUSTER comp6321_cluster AS failover_test.events_local
   ENGINE = Distributed(comp6321_cluster, failover_test, events_local, cityHash64(id))"
q "CREATE DATABASE IF NOT EXISTS failover_test"
q "CREATE TABLE failover_test.events (id UInt64, payload String)
   ENGINE = Distributed(comp6321_cluster, failover_test, events_local, cityHash64(id))"
virsh -c qemu:///system destroy ch-worker4
q "INSERT INTO failover_test.events SELECT number, 'during-outage' FROM numbers(5000) SETTINGS distributed_foreground_insert=1"
virsh -c qemu:///system start ch-worker4          # wait for sync as above
for ip in 19 130 220 184; do q "SELECT count() FROM failover_test.events_local" 192.168.122.$ip; done   # replicas of a shard must match; the two shards add up to 5000
q "DROP DATABASE failover_test ON CLUSTER comp6321_cluster SYNC"; q "DROP TABLE IF EXISTS failover_test.events SYNC"
```

**Whole shard down, partial results:**

```bash
q "SELECT arxiv_id FROM arxiv_minilm.papers ORDER BY cosineDistance(embedding,(SELECT embedding FROM arxiv_minilm.papers WHERE arxiv_id='1806.09823')) LIMIT 10 SETTINGS prefer_localhost_replica=0, skip_unavailable_shards=1"
```

Compare with the all-up top 10: only IDs stored on the surviving shard remain.

Not covered by these steps (and so not claimed): losing the keeper VM (the coordinator is the entry point and Keeper is a single member), and losing the host.

Automated version (runs all scenarios and records a timeline): `experiments/.venv/bin/python experiments/e4_failover.py --stamp run1`. It restarts every VM at the end, also on Ctrl-C.

## 6. E5: retrieval on the 100 evaluation questions

1. Questions: `eval/questions.md` (dev 40, test 60). Labels (`relevant arxiv_ids`) are empty until the team fills them in.
2. Embed each question with each model through Ollama, using the query format of the model: MiniLM raw text; Qwen3 `Instruct: Given a research paper title and abstract, retrieve semantically relevant research papers.\nQuery: <question>`. Normalise to unit length.

   ```bash
   docker start comp6321-ollama
   curl -s http://127.0.0.1:11434/api/embed -d '{"model":"qwen3-embedding:0.6b","input":"Instruct: Given a research paper title and abstract, retrieve semantically relevant research papers.\nQuery: How do diffusion models generate images?","options":{"num_ctx":8192}}' | head -c 200
   ```

3. Search each arm with the vector (as in step 3, HNSW, `ef=256`) and save the top 10 per question and model.
4. Pool the two top-10 lists per question into one labelling sheet **without showing which model found which paper**, and have two people judge relevance independently.
5. Score with the labels: nDCG@10, Recall@10, MRR@10 per model; compare on the 40 dev questions while tuning and report only the 60 test questions at the end.

Automated version: `experiments/.venv/bin/python experiments/e5_questions.py --stamp run1` (needs Ollama running) writes the pooled sheet to `eval/relevance_pool.csv`; after labelling, `experiments/.venv/bin/python experiments/score_labels.py` computes the metrics.

## 7. Plots and summary

```bash
experiments/.venv/bin/python experiments/make_plots.py --stamp run1     # PNG files in experiments/results/run1/plots/
experiments/.venv/bin/python experiments/summarize.py --stamp run1      # experiments/results/run1/SUMMARY.md
```

## 8. Shut down

```bash
docker stop comp6321-langgraph comp6321-ollama 2>/dev/null
for d in ch-worker1 ch-worker2 ch-worker3 ch-worker4 ch-keeper; do virsh -c qemu:///system shutdown $d; done
```
