#!/usr/bin/env bash
# Prepare a Python 3 environment with NumPy (the only runtime dependency).
# Works on WSL Ubuntu / Linux with Python 3.10+.
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON_BIN="${PYTHON:-python3}"

echo "Using $($PYTHON_BIN --version 2>&1) at $(command -v "$PYTHON_BIN")"

if [ "${CREATE_VENV:-0}" = "1" ]; then
  "$PYTHON_BIN" -m venv .venv
  # shellcheck disable=SC1091
  source .venv/bin/activate
  PYTHON_BIN=python
fi

"$PYTHON_BIN" -m pip install --upgrade pip
"$PYTHON_BIN" -m pip install -r requirements.txt
"$PYTHON_BIN" -c "import numpy; print('numpy', numpy.__version__)"
echo "Environment ready. Run: ./run.sh all"
