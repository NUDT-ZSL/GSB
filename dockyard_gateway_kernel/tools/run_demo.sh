#!/usr/bin/env bash
# 一键复现演示：生成“紧参数（问题态）”与“调优参数”两套运行，
# 分别用独立实现比对，跑单元测试，并输出参数对比账目。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SEED="${SEED:-20261204}"
N="${N:-180}"
TIGHT_DIR="data/runs/seed-${SEED}-n${N}-mc2-cc1-it120"
TUNED_DIR="data/runs/seed-${SEED}-n${N}-mc8-cc4-it260"

echo "==> 1/5 生成并裁决：紧参数 mc=2 cc=1 it=120（高峰压力场景）"
python3 run.py --seed "$SEED" --events "$N" --max-connections 2 --max-concurrency 1 --idle-timeout 120

echo "==> 2/5 生成并裁决：调优参数 mc=8 cc=4 it=260"
python3 run.py --seed "$SEED" --events "$N" --max-connections 8 --max-concurrency 4 --idle-timeout 260

echo "==> 3/5 独立连接池实现比对"
python3 tools/independent_pool_check.py "$TIGHT_DIR"
python3 tools/independent_pool_check.py "$TUNED_DIR"

echo "==> 4/5 单元测试"
python3 -m unittest discover -s tests

echo "==> 5/5 参数调整前后账目对比"
python3 tools/compare_runs.py "$TIGHT_DIR" "$TUNED_DIR"
