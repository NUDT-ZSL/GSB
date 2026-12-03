#!/usr/bin/env bash
# 一键：生成数据 -> 跑流水线 -> 重跑一致性差异报告 -> 运行测试。
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

PYTHON="${PYTHON:-python3}"

echo "== 1/4 生成固定种子样本 =="
"$PYTHON" -m spectra_lab.seed_data

echo "== 2/4 运行训练/反事实/评分流水线 =="
"$PYTHON" -m spectra_lab.pipeline

echo "== 3/4 两次重跑逐字段比对 =="
"$PYTHON" -m spectra_lab.rerun_check

echo "== 4/4 运行测试 =="
"$PYTHON" -m pytest tests/ -q

echo "全部完成。启动工作台：$PYTHON run.py"
