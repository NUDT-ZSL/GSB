#!/usr/bin/env bash
# 一键验收：环境 -> 生成 -> 全流程 -> pytest -> 进程内 verify -> 独立复算脚本。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"

echo "== [1/5] 安装依赖 =="
"$PYTHON" -m pip install -r requirements.txt >/dev/null

echo "== [2/5] 固定种子生成数据集 =="
"$PYTHON" swim_search.py generate --force

echo "== [3/5] 装载 / 检索 / 评估 / 持久化 =="
"$PYTHON" swim_search.py run --top-k 5

echo "== [4/5] pytest 单元与端到端测试 =="
"$PYTHON" -m pytest

echo "== [5/5] 验收核对（进程内 + 独立脚本） =="
"$PYTHON" swim_search.py verify
"$PYTHON" scripts/verify_acceptance.py

echo "ALL ACCEPTANCE STEPS PASSED"
