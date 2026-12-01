#!/usr/bin/env bash
# Reproducible end-to-end acceptance check for the pottery LOF kernel.
set -euo pipefail
cd "$(dirname "$0")/.."

export PYTHONPATH="$(pwd)${PYTHONPATH:+:$PYTHONPATH}"
echo "[1/2] 单元测试 (unittest)"
python3 -m unittest discover -s tests -p "test_*.py" -v
echo
echo "[2/2] 端到端验收 (scripts/acceptance_check.py)"
python3 scripts/acceptance_check.py "$@"
