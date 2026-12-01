#!/usr/bin/env bash
# Prepare the local offline Python environment and ensure NumPy is installed.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
echo "[setup] Python: $($PYTHON --version 2>&1) at $(command -v "$PYTHON")"
$PYTHON -m pip install --disable-pip-version-check -r requirements.txt
$PYTHON -c "import numpy; print(f'[setup] NumPy {numpy.__version__} ready')"
echo "[setup] done. Run: bash scripts/run_acceptance.sh"
