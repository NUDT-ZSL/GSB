#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON:-python3}"
DATA_DIR="${DATA_DIR:-$ROOT/data/field_cue_full}"
OUTPUT_DIR="${OUTPUT_DIR:-$ROOT/artifacts/field_lm/full}"
SCALE="${SCALE:-full}"
SEED="${SEED:-20261212}"

cd "$ROOT"

echo "[1/3] Generate deterministic ${SCALE} fixture at ${DATA_DIR}"
"$PYTHON_BIN" main.py generate --data-dir "$DATA_DIR" --scale "$SCALE" --seed "$SEED"

echo "[2/3] Run adaptation, audits, stability and version publication"
MALLOC_ARENA_MAX=2 OMP_NUM_THREADS=4 \
  "$PYTHON_BIN" main.py acceptance \
    --data-dir "$DATA_DIR" \
    --output-dir "$OUTPUT_DIR"

echo "[3/3] Run unit tests"
"$PYTHON_BIN" -m pytest tests -q

echo "Acceptance report: ${OUTPUT_DIR}/acceptance_report.json"
echo "Markdown report:   ${OUTPUT_DIR}/acceptance_report.md"
