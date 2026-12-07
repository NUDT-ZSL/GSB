#!/usr/bin/env bash
# 检查本机 Python 3 与 NumPy；SQLite 使用标准库 sqlite3，无需额外安装。
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
echo "[setup] Python: $($PYTHON --version 2>&1)"

if ! "$PYTHON" -c "import numpy" 2>/dev/null; then
  echo "[setup] 未检测到 NumPy，开始安装 requirements.txt …"
  "$PYTHON" -m pip install -r requirements.txt
else
  echo "[setup] NumPy 已就绪: $($PYTHON -c 'import numpy; print(numpy.__version__)')"
fi

"$PYTHON" -c "import sqlite3; print('[setup] sqlite3 就绪, SQLite', sqlite3.sqlite_version)"
echo "[setup] 完成。可运行: bash scripts/run_demo.sh"
