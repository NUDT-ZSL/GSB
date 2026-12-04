#!/usr/bin/env bash
# 电池试验平台：预取与通信重叠内核 —— 本机可重复一键流程。
# 流程：环境检查 -> 单元测试 -> 固定种子生成工作区 -> 四场景运行
#       -> 重放比对 -> 中断续训 -> 验收核对 -> 生成 Markdown 报告。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
PY="${PYTHON:-python3}"

mkdir -p workspace output run/logs

echo "== [1/5] Python / NumPy 环境 =="
"$PY" --version
if ! "$PY" -c "import numpy" >/dev/null 2>&1; then
  echo "NumPy 缺失，执行安装: $PY -m pip install -r requirements.txt"
  "$PY" -m pip install -r requirements.txt
fi
"$PY" -c "import numpy as np; print('NumPy', np.__version__)"
"$PY" -m pip show numpy 2>/dev/null | grep -E '^(Name|Version|Location)' || true

echo "== [2/5] 单元测试 =="
"$PY" -m unittest discover -s tests -v 2>&1 | tee run/logs/unittest.log

echo "== [3/5] 固定种子生成工作区并运行全部内核流程 =="
"$PY" -m battery_kernel.cli all --workspace workspace --output output 2>&1 | tee run/logs/all.log

echo "== [4/5] 关键产物 =="
echo "工作区输入: $ROOT/workspace/scenarios"
echo "逐训练步账目: $ROOT/output/<scenario>/step_accounts.jsonl / .csv"
echo "验收报告: $ROOT/output/VERIFICATION_REPORT.md"

echo "== [5/5] 完成 =="
echo "可单独重跑验收: PYTHONPATH=src $PY -m battery_kernel.cli verify --workspace workspace --output output"
