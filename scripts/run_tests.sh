#!/usr/bin/env bash
# Run the stdlib-unittest suite (no pytest required).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PYTHON_BIN="${PYTHON:-python3}"
"$PYTHON_BIN" -m unittest discover -s tests -v "$@"
