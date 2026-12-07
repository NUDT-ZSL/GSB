#!/usr/bin/env bash
# Prepare an offline-capable Python environment for the excavation pipeline.
# Prefers uv (fast, works even when python3-venv/ensurepip is unavailable);
# falls back to the system interpreter if NumPy is already importable.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"

if command -v uv >/dev/null 2>&1; then
  echo "[setup] creating .venv with uv using $PYTHON_BIN"
  uv venv --clear .venv --python "$PYTHON_BIN"
  uv pip install --python .venv/bin/python -r requirements.txt
  PY=.venv/bin/python
else
  echo "[setup] uv not found; checking $PYTHON_BIN for NumPy"
  "$PYTHON_BIN" -c "import numpy" 2>/dev/null || {
    echo "[setup] NumPy missing. Install with: $PYTHON_BIN -m pip install -r requirements.txt"
    exit 1
  }
  PY="$PYTHON_BIN"
fi

"$PY" -c "import numpy, sqlite3; print('[setup] OK numpy', numpy.__version__, '| sqlite', sqlite3.sqlite_version)"
echo "[setup] done. Run: $PY run_pipeline.py all"
