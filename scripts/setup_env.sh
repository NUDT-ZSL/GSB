#!/usr/bin/env bash
# Prepare the local Python environment for SmokeEgress (NumPy only).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PYTHON_BIN="${PYTHON:-python3}"
echo "Using $($PYTHON_BIN --version) at $(command -v "$PYTHON_BIN")"

if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
    echo "NumPy not found; installing from requirements.txt ..."
    "$PYTHON_BIN" -m pip install -r requirements.txt
else
    "$PYTHON_BIN" -c "import numpy; print('NumPy', numpy.__version__, 'already available')"
fi

"$PYTHON_BIN" -c "import numpy; print('environment ready')"
