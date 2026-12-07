#!/usr/bin/env bash
# 一键复现整条链路：环境检查 -> 固定种子数据 -> 批量分析 -> 敏感性 -> 验收 -> 单元测试。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "== [1/5] 环境检查 =="
"$PYTHON_BIN" -c "import numpy; print('numpy', numpy.__version__)"

echo "== [2/5] 生成固定种子数据（可与 data/buoy_readings.csv 比对） =="
"$PYTHON_BIN" -m buoy_corr generate-data --config configs/buoy_config.json

echo "== [3/5] 运行批量分块相关分析 =="
"$PYTHON_BIN" -m buoy_corr run --config configs/buoy_config.json

echo "== [4/5] 正则化强度敏感性分析 =="
"$PYTHON_BIN" -m buoy_corr sensitivity --config configs/buoy_config.json

echo "== [5/5] 端到端验收 + 单元测试 =="
"$PYTHON_BIN" tests/acceptance.py
"$PYTHON_BIN" -m pytest tests/test_core.py

echo "全部完成。产物见 output/ 与 acceptance_out/。"
