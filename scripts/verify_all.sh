#!/usr/bin/env bash
# Run syntax checks, unit tests, byte reproducibility and acceptance checks.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== compileall =="
python3 -m compileall -q aquafarm run_pipeline.py scripts tests

echo "== unit tests =="
PYTHONPATH="$ROOT" python3 -m unittest discover -s tests -v

echo "== reproducibility =="
bash "$ROOT/scripts/reproducibility_check.sh"

echo "== demo artifact acceptance =="
python3 "$ROOT/scripts/acceptance_check.py" \
  --input-dir "$ROOT/data/input/BATCH-DEMO-0001" \
  --output-dir "$ROOT/data/output/BATCH-DEMO-0001" \
  --db-path "$ROOT/data/aquafarm.sqlite3"

echo "ALL VERIFICATION CHECKS PASSED"
