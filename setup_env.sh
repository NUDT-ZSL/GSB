#!/usr/bin/env bash
# Prepare the offline-capable Python environment for the soil spatial pipeline.
# Uses the interpreter already on PATH (the feedback base venv ships the stack);
# falls back to pip install -r requirements.txt when a dependency is missing.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"

echo "[setup] Python: $($PYTHON_BIN --version 2>&1) at $(command -v "$PYTHON_BIN")"
if "$PYTHON_BIN" - <<'PY'
import importlib.util, sqlite3, sys
missing = [m for m in ("numpy", "scipy", "sklearn") if importlib.util.find_spec(m) is None]
if missing:
    print("missing:", ", ".join(missing))
    sys.exit(1)
print("numpy/scipy/scikit-learn/sqlite3 available")
PY
then
  echo "[setup] all required packages already importable; nothing to install."
else
  echo "[setup] installing requirements with pip ..."
  "$PYTHON_BIN" -m pip install --upgrade pip
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi
"$PYTHON_BIN" -c "import numpy, scipy, sklearn, sqlite3; print('[setup] OK:', numpy.__version__, scipy.__version__, sklearn.__version__, 'sqlite', sqlite3.sqlite_version)"
