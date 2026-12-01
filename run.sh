#!/usr/bin/env bash
# Executable entry point for the brush-depth kernel.
# Usage: ./run.sh all | generate | validate | run | verify | snapshot ...
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON:-python3}"

if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
    echo "numpy is required. Install it with: $PYTHON_BIN -m pip install -r requirements.txt" >&2
    exit 3
fi

exec "$PYTHON_BIN" -m brushdepth.cli "$@"
