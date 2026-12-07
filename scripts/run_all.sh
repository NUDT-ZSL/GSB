#!/usr/bin/env bash
# 一键执行：环境检查 -> 确定性生成样本 -> 评价 -> 重跑比对 -> 双跑复现 -> 验收 -> 单元测试。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
SEED="${SEED:-20261208}"
DATA="data/sample_seed_${SEED}"
RUN_DIR="output/runs/seed${SEED}"
RERUN_DIR="output/runs/seed${SEED}_rerun"

echo "== [1/7] Python 与 NumPy 环境检查 =="
"$PYTHON" -c "import numpy; print('numpy', numpy.__version__)"

echo "== [2/7] 生成固定整数种子样本 seed=${SEED} =="
"$PYTHON" -m recwb.cli generate --seed "$SEED" --out "$DATA"

echo "== [3/7] 首次执行完整评价流程 =="
"$PYTHON" -m recwb.cli run --data "$DATA" --config configs/default.json --out "$RUN_DIR"

echo "== [4/7] 重跑并按学员×技能点与历史明细逐项比对 =="
"$PYTHON" -m recwb.cli run --data "$DATA" --config configs/default.json --out "$RERUN_DIR"
"$PYTHON" -m recwb.cli compare --a "$RUN_DIR" --b "$RERUN_DIR" \
  --report output/comparison_rerun.json

echo "== [5/7] 同一固定样本与配置双跑复现核对 =="
"$PYTHON" -m recwb.cli reproduce --data "$DATA" --config configs/default.json --root output/repro

echo "== [6/7] 题面验收场景（真值核对/单资源/冷启动/注入/一致性） =="
"$PYTHON" -m recwb.cli acceptance --report output/acceptance_report.json

echo "== [7/7] 单元测试 =="
"$PYTHON" -m unittest discover -s tests -v

echo "ALL DONE: 报告见 ${RUN_DIR}/report.md，验收见 output/acceptance_report.json"
