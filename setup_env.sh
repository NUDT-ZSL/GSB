#!/usr/bin/env bash
# Prepare the Python 3 runtime and required NumPy (matplotlib optional for PNG views).
set -euo pipefail
PY="${PYTHON:-python3}"
"$PY" --version
if ! "$PY" -c "import numpy" 2>/dev/null; then
  "$PY" -m pip install --user "numpy>=1.24"
fi
if ! "$PY" -c "import matplotlib" 2>/dev/null; then
  "$PY" -m pip install --user "matplotlib>=3.7" || echo "[setup] matplotlib unavailable; SVG views still generated"
fi
"$PY" -c "import numpy; print('env ok: numpy', numpy.__version__)"
