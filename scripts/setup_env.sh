#!/usr/bin/env bash
# Prepare the local offline runtime: Python 3 + NumPy + stdlib sqlite3.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SYSTEM_PY="${PYTHON:-python3}"
echo "[setup] system interpreter: $($SYSTEM_PY -c 'import sys; print(sys.executable)')"
"$SYSTEM_PY" -c "import sys; assert sys.version_info >= (3, 10), 'Python 3.10+ required'"

if [ -x .venv/bin/python ]; then
  echo "[setup] existing .venv detected, skipping creation"
elif command -v uv >/dev/null 2>&1; then
  echo "[setup] creating .venv with uv"
  uv venv .venv --python /usr/bin/python3 || uv venv .venv
  uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
else
  echo "[setup] creating .venv with stdlib venv"
  "$SYSTEM_PY" -m venv .venv || {
    echo "[setup] venv module unavailable; falling back to $SYSTEM_PY (ensure numpy is installed)"
  }
  if [ -x .venv/bin/python ]; then
    .venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
  fi
fi

if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  PY="$SYSTEM_PY"
  "$PY" -m pip install -r requirements.txt -r requirements-dev.txt 2>/dev/null || true
fi

"$PY" -c "import numpy; print('[setup] numpy', numpy.__version__)"
"$PY" -c "import sqlite3; print('[setup] sqlite3', sqlite3.sqlite_version)"
if "$PY" -m pytest --version >/dev/null 2>&1; then
  echo "[setup] pytest available"
else
  echo "[setup] pytest missing; install with: $PY -m pip install -r requirements-dev.txt"
fi
echo "[setup] done. Use: bash scripts/run_check.sh"
