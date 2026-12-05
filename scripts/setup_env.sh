#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON:-python3}"
"$PYTHON_BIN" --version
if "$PYTHON_BIN" -m venv .venv && ./.venv/bin/python -m pip --version >/dev/null 2>&1; then
  ./.venv/bin/python -m pip install --upgrade pip
  ./.venv/bin/python -m pip install -r requirements.txt
  ./.venv/bin/python - <<'PY'
import numpy as np
print(f"NumPy {np.__version__} ready")
PY
  echo "环境准备完成: $ROOT_DIR/.venv"
else
  rm -rf "$ROOT_DIR/.venv"
  echo "python3-venv/ensurepip 不可用，回退到当前 Python 的 pip 环境"
  "$PYTHON_BIN" -m pip install -r requirements.txt
  "$PYTHON_BIN" - <<'PY'
import numpy as np
print(f"NumPy {np.__version__} ready")
PY
  echo "环境准备完成: 当前 Python ($PYTHON_BIN)"
fi
