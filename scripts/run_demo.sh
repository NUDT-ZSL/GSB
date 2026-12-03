#!/usr/bin/env bash
# 跨语言缓存新鲜度裁决内核 —— 端到端演示与验收。
# 用法：bash scripts/run_demo.sh
# 仅依赖 Python 3.10+ 标准库与 sqlite3。
set -euo pipefail

cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"

mkdir -p output data

echo "== [1/8] 生成固定种子样本工程 =="
"$PY" main.py --config config/kernel.json generate

echo "== [2/8] 全回源基准时间线（关闭缓存，独立基准） =="
"$PY" main.py --config config/kernel.json baseline \
  --timeline --events sample/events.json \
  --output output/baseline_timeline.json > output/baseline_console.log
tail -n 3 output/baseline_console.log

echo "== [3/8] 带缓存内核时间线（全新 SQLite，含精确失效） =="
"$PY" main.py --config config/kernel.json run \
  --timeline --events sample/events.json --reset-db \
  --output output/run_timeline.json > output/run_console.log
tail -n 8 output/run_console.log

echo "== [4/8] 与全回源基准逐篇比对 =="
"$PY" main.py --config config/kernel.json compare \
  --baseline output/baseline_timeline.json \
  --actual output/run_timeline.json \
  --output output/comparison_report.json | tee output/compare_console.log

echo "== [5/8] SQLite 账本按语种对汇总 =="
"$PY" main.py --config config/kernel.json report \
  --output output/ledger_summary.json > output/report_console.log

echo "== [6/8] 重启后依赖反查 + 手工事件失效范围核对 =="
"$PY" main.py --config config/kernel.json deps \
  --doc DOC-EN-QUANTUM-01 --output output/deps_before_manual.json | tee output/deps_before_manual.log
"$PY" main.py --config config/kernel.json apply-events \
  --events sample/events_manual.json --output output/manual_apply.json | tee output/manual_apply.log
"$PY" main.py --config config/kernel.json deps \
  --doc DOC-EN-QUANTUM-01 --output output/deps_after_manual.json | tee output/deps_after_manual.log
"$PY" main.py --config config/kernel.json deps \
  --index-version idx-v2-20260110 --output output/deps_index_v2.json \
  > output/deps_index_v2.log
tail -n 4 output/deps_index_v2.log
"$PY" main.py --config config/kernel.json deps \
  --index-version idx-v1-20260101 --output output/deps_index_v1.json \
  > output/deps_index_v1.log
cat output/deps_index_v1.log

echo "== [7/8] 手工事件后定向查询回源（应读到 DOC-EN-QUANTUM-01 v3） =="
"$PY" main.py --config config/kernel.json run \
  --queries sample/queries_followup.jsonl \
  --output output/followup_after_manual.json | tee output/followup_console.log
"$PY" main.py --config config/kernel.json reconcile \
  --output output/reconcile_report.json | tee output/reconcile_console.log

echo "== [8/8] 单元测试 + 独立验收脚本（临时工作区全流程断言） =="
"$PY" -m unittest discover -s tests -v 2>&1 | tee output/unittest.log
"$PY" scripts/verify_acceptance.py

echo
echo "演示完成。关键产物："
echo "  output/baseline_timeline.json     全回源独立基准"
echo "  output/run_timeline.json          缓存内核逐查询判定与召回明细"
echo "  output/comparison_report.json     逐篇集合/排序比对与语种对汇总"
echo "  output/manual_apply.json          手工事件失效清单摘要"
echo "  output/reconcile_report.json      缓存/依赖/版本一致性校验"
echo "  output/acceptance_report.json     端到端验收逐项结果"
echo "  data/kernel.db                    持久化缓存与依赖索引（SQLite）"
