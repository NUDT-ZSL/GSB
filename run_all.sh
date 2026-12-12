#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON:-python3}"

echo "== Python: $($PYTHON_BIN --version) =="
"$PYTHON_BIN" -m compileall -q main.py oral_archive scripts tests
"$PYTHON_BIN" -m unittest discover -s tests -v
"$PYTHON_BIN" scripts/run_acceptance.py --generate
