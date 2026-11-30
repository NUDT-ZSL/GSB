#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if ! python3 -m venv .venv; then
  if command -v virtualenv >/dev/null 2>&1; then
    virtualenv --clear .venv
  else
    echo "Unable to create a virtual environment (install python3-venv or virtualenv)." >&2
    exit 1
  fi
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements-dev.txt

echo "Environment ready: $ROOT_DIR/.venv/bin/python"

