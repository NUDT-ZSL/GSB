#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
OUT="${OUT:-artifacts/rootbatch-acceptance}"

# 数据缺失时 acceptance 会自动生成；这里先显式生成并跑单元测试。
bash scripts/generate_data.sh
"$PYTHON_BIN" -m pytest -q
"$PYTHON_BIN" -m rootbatch.acceptance --data-root data --out "$OUT" \
  --perf-rounds "${PERF_ROUNDS:-5}" --perf-iters "${PERF_ITERS:-10}" \
  "$@"
