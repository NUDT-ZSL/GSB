#!/usr/bin/env bash
# 一键复现整条链路：固定种子样本 -> 演示方案集 -> 局部修改/比选 -> 31 项验收 -> 单元测试。
# 用法：bash scripts/run_all.sh [plans_dir]
set -euo pipefail
cd "$(dirname "$0")/.."

ROOT="${1:-plans}"
SEED="${SEED:-20261208}"
PYTHON="${PYTHON:-python3}"

echo "== [1/4] 环境检查 =="
"$PYTHON" -c "import numpy; print('numpy', numpy.__version__)"

echo "== [2/4] 生成固定种子样本与标注 =="
"$PYTHON" run.py fixtures --data-dir data --seed "$SEED"

echo "== [3/4] 全量方案集 + 增量修改 + 比选 + 31 项验收 =="
"$PYTHON" run.py all --root "$ROOT" --seed "$SEED" \
  --report artifacts/acceptance/acceptance_report.json

echo "== [4/4] pytest 单元测试 =="
"$PYTHON" -m pytest tests -q

echo "ALL DONE. 报告: artifacts/acceptance/acceptance_report.json ; 方案目录: $ROOT"
