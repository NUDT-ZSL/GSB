#!/usr/bin/env bash
# 准备 Python 运行环境并安装 NumPy 与 soundfile（幂等）。
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
"$PY" --version
"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r requirements.txt
"$PY" scripts/check_env.py
