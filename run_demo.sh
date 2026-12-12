#!/usr/bin/env bash
# 一键复跑：生成 -> 模拟 -> 审计 -> 独立核验 -> 按组/按消息回查
# 注意：避免使用 GROUPS 等 bash 内置变量名
set -euo pipefail

DEMO_WORK="${1:-".work/demo"}"
DEMO_MESSAGES="${2:-"80000"}"
DEMO_N_GROUPS="${3:-"12"}"
DEMO_N_SLOTS="${4:-"12"}"

echo "== 生成输入（${DEMO_MESSAGES} 消息 / ${DEMO_N_GROUPS} 组 / ${DEMO_N_SLOTS} 槽位） =="
python3 -m bus_adjudicator generate \
  --in-dir "${DEMO_WORK}/input" --messages "${DEMO_MESSAGES}" \
  --groups "${DEMO_N_GROUPS}" --slots "${DEMO_N_SLOTS}" \
  --burst --burst-multiplier 5 --preempt-prob 0.9

echo "== 模拟推进并导出权威事件 =="
python3 -m bus_adjudicator simulate \
  --in-dir "${DEMO_WORK}/input" --out-dir "${DEMO_WORK}/simulate"

echo "== 审计回放业务声明与投递记录 =="
python3 -m bus_adjudicator audit \
  --in-dir "${DEMO_WORK}/input" --out-dir "${DEMO_WORK}/audit"

echo "== 独立重算核验 =="
python3 -m bus_adjudicator verify \
  --in-dir "${DEMO_WORK}/input" --out-dir "${DEMO_WORK}/simulate"
python3 -m bus_adjudicator verify \
  --in-dir "${DEMO_WORK}/input" --out-dir "${DEMO_WORK}/audit"

echo "== 按组回查（组 0，前 5 条） =="
python3 -m bus_adjudicator query \
  --out-dir "${DEMO_WORK}/simulate" --group-id 0 --limit 5

echo "全部完成。SQLite 与 verdict.json 位于 ${DEMO_WORK}/"
