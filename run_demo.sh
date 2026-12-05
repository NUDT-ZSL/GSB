#!/usr/bin/env bash
# 端到端演示：生成 -> 全量运行 -> 独立核验 -> 验收自检 -> 测试
# 另含中断/续算演示序列（见脚本末尾注释命令）。
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"

echo "== [1/4] 生成确定性场景与事件流 =="
"$PY" main.py generate

echo "== [2/4] 全量运行 12 轮（写 SQLite 与产物） =="
"$PY" main.py run

echo "== [3/4] 独立加权聚合核算 =="
"$PY" main.py verify

echo "== [4/4] 验收自检 =="
"$PY" main.py selftest

echo
echo "演示完成。产物：data/（scenario.json, event_stream.jsonl, ocean_fl.db）、outputs/（报告与账目）。"
echo "中断续算演示："
echo "  $PY main.py run --stop-after 5 && $PY main.py run --resume   # 首次 run 会自动重建库"
