#!/usr/bin/env bash
# Prepare/use the local Python environment and run the full offline audit.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
if [ ! -x ".venv/bin/python" ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --clear .venv --python "$PYTHON"
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    "$PYTHON" -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
  fi
fi

.venv/bin/python run_audit.py "$@"
