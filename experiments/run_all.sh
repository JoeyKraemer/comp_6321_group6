#!/usr/bin/env bash
# Run E1-E5, plots and summary for each run name given as argument, one after another.
# Usage: SSHPASS=<vm root pw> CLICKHOUSE_PASSWORD=<pw> experiments/run_all.sh run2 run3
set -u
cd "$(dirname "$0")/.."
PY=${PY:-experiments/.venv/bin/python}
for RUN in "$@"; do
  mkdir -p "experiments/results/$RUN/logs"
  for step in e1_inventory e2_retrieval e3_concurrency e4_failover e5_questions; do
    echo "$(date +%T) $RUN $step"
    $PY -u "experiments/$step.py" --stamp "$RUN" > "experiments/results/$RUN/logs/${step%%_*}.log" 2>&1 || echo "  FAILED: $step (see log)"
  done
  $PY experiments/make_plots.py --stamp "$RUN" > "experiments/results/$RUN/logs/plots.log" 2>&1
  $PY experiments/summarize.py --stamp "$RUN" >> "experiments/results/$RUN/logs/plots.log" 2>&1
  echo "$(date +%T) $RUN done"
done
