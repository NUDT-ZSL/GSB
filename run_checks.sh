#!/usr/bin/env bash
# 一键运行验收测试、独立重算比对与全批次模拟
set -euo pipefail
cd "$(dirname "$0")"

echo "== Python 版本 =="
python3 --version

echo "== 1) unittest 验收套件（含独立调度模拟器逐项比对） =="
python3 -m unittest discover -s tests -v

echo "== 2) 人工反转样本：主引擎 vs 独立调度模拟器 =="
python3 -m handover_sim.cli check samples/manifests/ho_reversal_deadlock.json

echo "== 3) 全批次模拟（JSON 报告 + SQLite 持久化 + 线程批处理） =="
python3 -m handover_sim.cli batch samples/handover_batch_20261202.json \
  --output-dir reports --db reports/handover_runs.db

echo "全部检查完成，报告位于 reports/"
