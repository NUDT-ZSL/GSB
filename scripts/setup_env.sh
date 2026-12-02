#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"

echo "[setup] Python: $($PYTHON_BIN --version 2>&1) ($(command -v "$PYTHON_BIN"))"
$PYTHON_BIN -m pip install --upgrade pip
$PYTHON_BIN -m pip install -r requirements.txt
$PYTHON_BIN - <<'PY'
import numpy as np
print(f"[setup] NumPy {np.__version__} ready")
PY

if [[ "${CREATE_VENV:-0}" == "1" ]]; then
  if command -v uv >/dev/null 2>&1; then
    echo "[setup] Creating .venv with uv and $PYTHON_BIN"
    uv venv .venv --python "$PYTHON_BIN" --allow-existing
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    echo "[setup] Creating .venv with $PYTHON_BIN"
    $PYTHON_BIN -m venv .venv
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -r requirements.txt
  fi
  .venv/bin/python - <<'PY'
import numpy as np
print(f"[setup] .venv NumPy {np.__version__} ready")
PY
fi

echo "[setup] Done. Run: ./bin/wildlife-loader check-env"
