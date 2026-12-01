#!/usr/bin/env bash
# 一键复现雨季巡检匹配结论：生成确定性输入 -> 目录/排程/台账 -> 回放验证 -> 边界样本。
set -euo pipefail
cd "$(dirname "$0")/.."

SEED="${SEED:-20261202}"
INPUT_DIR="input/rainy_season"
OUTPUT_DIR="output/rainy_season"

echo "== [1/5] 确定性生成输入（seed=${SEED}） =="
python3 cli.py gen --seed "${SEED}" --out "${INPUT_DIR}"

echo "== [2/5] 构建统一目录、匹配排程、回退与 SQLite 台账 =="
python3 cli.py run --input "${INPUT_DIR}" --out "${OUTPUT_DIR}"

echo "== [3/5] 逐窗口回放验证 =="
python3 cli.py verify --input "${INPUT_DIR}" --plan "${OUTPUT_DIR}/plan.json" \
  --db "${OUTPUT_DIR}/ledger.sqlite3" --report "${OUTPUT_DIR}/verify_report.json"

echo "== [4/5] 逐站诊断视图（EDGE-06 存储回退场景） =="
python3 cli.py diagnose --db "${OUTPUT_DIR}/ledger.sqlite3" --station EDGE-06

echo "== [5/5] 人工边界样本 + 跨目录逐字节复现 =="
python3 cli.py boundary --report output/boundary_report.json

echo "全部流程完成。产物见 ${OUTPUT_DIR}/ 与 output/boundary_report.json"
