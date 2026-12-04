#!/usr/bin/env bash
# 一键全流程：生成样本 → 评估出报告 → 单元测试 → 端到端验收。
set -euo pipefail

cd "$(dirname "$0")/.."

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python3; fi
fi

echo "== Python: $($PY --version) =="
$PY run.py generate
$PY run.py evaluate --input data/input --output reports/report.json
$PY -m unittest discover -s tests -t .
$PY scripts/verify.py

echo
echo "全部完成：reports/report.json、reports/report.md、data/ground_truth.json"
