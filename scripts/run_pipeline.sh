#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON:-/home/liang/.feedback/python-base/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi
OUT_DIR="${OUT_DIR:-artifacts/air_migration}"
DATA_DIR="${DATA_DIR:-data}"
GENERATE_DATA="${GENERATE_DATA:-1}"

cd "$ROOT"
if [[ "$GENERATE_DATA" == "1" ]]; then
  PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m air_migration.cli generate --root "$ROOT" --data "$DATA_DIR" --seed 20261212
fi
PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m air_migration.cli run --root "$ROOT" --data "$DATA_DIR" --out "$OUT_DIR"
PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" -m air_migration.cli validate --out "$OUT_DIR"
