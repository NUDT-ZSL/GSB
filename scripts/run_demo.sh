#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON="${PYTHON:-.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

"$PYTHON" -m chip_inspector generate --out data --seed 20261130 --samples 5
"$PYTHON" -m chip_inspector process --data data --out outputs --force
"$PYTHON" -m chip_inspector incremental-demo --data data --out outputs
"$PYTHON" -m chip_inspector verify --out outputs
"$PYTHON" -m pytest -q

