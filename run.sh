#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! python3 -c "import numpy" >/dev/null 2>&1; then
  echo "[event-ops] NumPy is required. Install it with:"
  echo "  python3 -m pip install -r requirements.txt"
  exit 1
fi

exec python3 app.py "$@"
