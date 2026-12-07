#!/usr/bin/env bash
# 准备离线重建内核所需的 Python 环境（仅依赖 NumPy；账目使用标准库 sqlite3）。
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
echo "[setup] Python: $($PY --version 2>&1)"

if ! $PY -c "import numpy" >/dev/null 2>&1; then
  echo "[setup] 未检测到 NumPy，开始安装 requirements.txt ..."
  $PY -m pip install -r requirements.txt
else
  echo "[setup] NumPy 已可用: $($PY -c 'import numpy; print(numpy.__version__)')"
fi

$PY -c "import sqlite3; print('[setup] sqlite3', sqlite3.sqlite_version)"
echo "[setup] 环境就绪。运行: python3 run.py"
