#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
echo "Using $($PYTHON --version)"

if [ "${USE_VENV:-1}" = "1" ] && "$PYTHON" -m venv .venv 2>/tmp/csm_venv_error.log; then
  if .venv/bin/python -m pip --version >/dev/null 2>&1; then
    # shellcheck disable=SC1091
    source .venv/bin/activate
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
    python - <<'PY'
import numpy as np
print(f"NumPy {np.__version__} ready in .venv")
PY
    exit 0
  fi
  echo "Virtualenv pip is unavailable; falling back to the active Python interpreter."
else
  echo "Virtualenv creation unavailable; falling back to the active Python interpreter."
  cat /tmp/csm_venv_error.log 2>/dev/null || true
fi

"$PYTHON" -m pip install -r requirements.txt
"$PYTHON" - <<'PY'
import sys
import numpy as np
print(f"NumPy {np.__version__} ready in {sys.executable}")
PY
