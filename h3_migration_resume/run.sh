#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

SEED="${SEED:-20261207}"
DATA_DIR="samples/deterministic-seed-${SEED}"
OUTPUT_DIR="output/deterministic-seed-${SEED}"

python3 -m h3_resume.cli generate --seed "$SEED" --out "$DATA_DIR"
python3 -m h3_resume.cli validate --input "$DATA_DIR"
python3 -m h3_resume.cli analyze --input "$DATA_DIR" --output "$OUTPUT_DIR"
python3 -m unittest discover -s tests -v
