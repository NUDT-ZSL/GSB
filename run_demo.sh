#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -x .venv/bin/python ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --seed .venv
  else
    python3 -m venv .venv
  fi
fi

if ! .venv/bin/python -c 'import numpy' >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    .venv/bin/python -m pip install -r requirements.txt
  fi
fi

.venv/bin/python -m waferpack all --root .
.venv/bin/python -m unittest discover -s tests -v
