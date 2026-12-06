#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ -x .venv/bin/python ]]; then
  PYTHON=./.venv/bin/python
else
  PYTHON=python3
fi

"$PYTHON" generate_sample.py
"$PYTHON" main.py run
"$PYTHON" run_acceptance.py
