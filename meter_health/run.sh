#!/usr/bin/env bash
# 确定性端到端入口：生成样本 -> 全量评估(V1/V2) -> 增量重算 -> 核验 -> 确定性自检
# 仅依赖 Python 3 标准库，产物写入 ./out
set -euo pipefail

cd "$(dirname "$0")"
export PYTHONPATH="${PYTHONPATH:-}:$(pwd)"

python3 -m meter_health.cli all
python3 -m unittest discover -s tests -v
