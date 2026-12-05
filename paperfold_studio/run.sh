#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON:-python3}"
if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi
exec "$PYTHON_BIN" main.py check "$@"
