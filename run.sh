#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "Using ${PYTHON_BIN}:"
"${PYTHON_BIN}" --version

# This project uses only the Python standard library; no pip install is needed.
"${PYTHON_BIN}" main.py all
