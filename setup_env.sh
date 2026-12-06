#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="${PYTHON:-python3}"

echo "[setup] Python: $($PYTHON_BIN --version 2>&1)"
"$PYTHON_BIN" -m pip install --upgrade pip
"$PYTHON_BIN" -m pip install -r requirements.txt
"$PYTHON_BIN" - <<'PY'
import numpy as np
print(f"[setup] NumPy {np.__version__} ready")
PY

echo "[setup] Done. Run: python3 main.py all"
