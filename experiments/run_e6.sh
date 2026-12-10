#!/usr/bin/env bash
# Build the category-sharded copy once, then run E6 for each run name given (waits for run_all.sh if WAIT_PID is set).
# Usage: WAIT_PID=<pid> CLICKHOUSE_PASSWORD=<pw> experiments/run_e6.sh run1 run2 run3
set -u
cd "$(dirname "$0")/.."
PY=${PY:-experiments/.venv/bin/python}
[ -n "${WAIT_PID:-}" ] && while kill -0 "$WAIT_PID" 2>/dev/null; do sleep 20; done
mkdir -p experiments/results/e6_logs
echo "$(date +%T) build"
(cd experiments && $PY -u build_papers_by_cat.py) > experiments/results/e6_logs/build.log 2>&1 || { echo "build FAILED"; exit 1; }
for RUN in "$@"; do
  echo "$(date +%T) $RUN e6 prefilter"
  (cd experiments && $PY -u e6_pruning.py --stamp "$RUN") > "experiments/results/e6_logs/${RUN}_prefilter.log" 2>&1 || echo "  FAILED"
done
echo "$(date +%T) run1 e6 postfilter"
(cd experiments && $PY -u e6_pruning.py --stamp run1 --strategy postfilter) > experiments/results/e6_logs/run1_postfilter.log 2>&1 || echo "  FAILED"
echo "$(date +%T) e6 done"
