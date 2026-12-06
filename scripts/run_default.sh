#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PYTHON="$ROOT/.venv/bin/python"
else
  PYTHON="python3"
fi

"$PYTHON" run_pipeline.py \
  --seed 42 \
  --pruning-ratio 0.25 \
  --group-width 4 \
  --degradation-tolerance 0.05 \
  --batch-size 64 \
  --benchmark-batch-size 512 \
  --benchmark-repeats 50 \
  --benchmark-warmup 10 \
  --run-id run-seed42-p025-w4-tol005 \
  "$@"

"$PYTHON" run_pipeline.py query --db-path data/emergency_pruning.sqlite3 --label tent --run-id run-seed42-p025-w4-tol005
