#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ -x .venv/bin/python ] && .venv/bin/python -c 'import numpy' >/dev/null 2>&1; then
  PYTHON_BIN=.venv/bin/python
fi
export PYTHONPATH="${PWD}${PYTHONPATH:+:${PYTHONPATH}}"
"$PYTHON_BIN" -m fire_drill_eval run-all \
  --sample-config configs/default_drill.json \
  --plan-config configs/plan_night.json \
  --output-dir outputs/default
"$PYTHON_BIN" -m fire_drill_eval selftest --output-root outputs/selftest
"$PYTHON_BIN" -m fire_drill_eval verify --output-dir outputs/default
