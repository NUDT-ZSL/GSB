#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3}"

verify_python() {
  "$1" - <<'PY'
import sqlite3
import sys
import numpy as np
print(f"Python {sys.version.split()[0]}")
print(f"NumPy {np.__version__}")
print(f"sqlite3 {sqlite3.sqlite_version}")
PY
}

if "$PYTHON_BIN" -c 'import numpy, sqlite3' >/dev/null 2>&1; then
  echo "当前 Python 已具备 NumPy 与 sqlite3，跳过虚拟环境创建。"
  verify_python "$PYTHON_BIN"
  exit 0
fi

if [ ! -x .venv/bin/python ]; then
  if "$PYTHON_BIN" -m venv .venv; then
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -r requirements.txt
  else
    echo "python3-venv/ensurepip 不可用，改用当前解释器安装依赖。" >&2
    "$PYTHON_BIN" -m pip install -r requirements.txt
  fi
fi

if [ -x .venv/bin/python ] && .venv/bin/python -c 'import numpy, sqlite3' >/dev/null 2>&1; then
  verify_python .venv/bin/python
else
  verify_python "$PYTHON_BIN"
fi
