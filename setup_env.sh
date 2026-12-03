#!/usr/bin/env bash
# Prepare a local Python 3 environment for the cave-survey toolkit.
# The base interpreter already provides NumPy and Flask in this image;
# this script optionally creates an isolated .venv and installs the deps.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if [ ! -d .venv ]; then
  "$PY" -m venv .venv
  ./.venv/bin/python -m pip install --upgrade pip
  ./.venv/bin/pip install -r requirements.txt
fi
echo "Environment ready. Run: ./.venv/bin/python run_cave.py verify"
