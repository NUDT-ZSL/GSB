#!/usr/bin/env bash
# 一键复现：生成确定性样本 -> 跑 canonical 全流程 -> 运行验收自检 -> pytest
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
SEED="${SEED:-20261204}"
WS="workspace"

echo "== [1/4] 生成确定性样本 seed=${SEED} =="
"${PYTHON}" -m woodcraft generate --seed "${SEED}" --out "${WS}/sample_seed_${SEED}"

echo "== [2/4] 运行 canonical 全流程 =="
"${PYTHON}" -m woodcraft run-sample \
  --sample "${WS}/sample_seed_${SEED}" \
  --seed "${SEED}" \
  --out "${WS}/run_canonical" \
  --db "${WS}/woodcraft.db" \
  --sample-id "sample_seed_${SEED}"

echo "== [3/4] 验收自检（真值核对 + 缺步/乱序/漂移/元缺口 + 确定性） =="
"${PYTHON}" -m woodcraft verify --workspace "${WS}/acceptance"

echo "== [4/4] pytest =="
"${PYTHON}" -m pytest -q

echo "全部完成。关键产物见 ${WS}/run_canonical/ 与 ${WS}/acceptance/acceptance_report.json"
