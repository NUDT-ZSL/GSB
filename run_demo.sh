#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-./.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi
"$PYTHON" generate_sample.py
"$PYTHON" main.py run
"$PYTHON" run_acceptance.py
printf '\nDemo complete. Open output/diagnostic.html\n'
