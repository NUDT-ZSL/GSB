#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -x .venv/bin/python ]]; then
  if command -v virtualenv >/dev/null 2>&1; then
    virtualenv .venv
  else
    python3 -m venv .venv
  fi
fi

./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt

echo "Environment ready: $(./.venv/bin/python -c 'import sys; print(sys.version.split()[0])')"
