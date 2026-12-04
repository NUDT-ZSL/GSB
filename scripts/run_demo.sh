#!/usr/bin/env bash
# Generate the fixed-seed sample, run the kernel, verify acceptance invariants,
# demonstrate duplicate batch rejection, and query cross-batch history.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SEED="${SEED:-20261205}"
BATCH_ID="${BATCH_ID:-BATCH-DEMO-0001}"
SECOND_BATCH_ID="${SECOND_BATCH_ID:-BATCH-DEMO-0002}"
INPUT_DIR="$ROOT/data/input/$BATCH_ID"
OUTPUT_DIR="$ROOT/data/output/$BATCH_ID"
REPEAT_OUTPUT_DIR="$ROOT/data/output/${BATCH_ID}-repeat"
SECOND_OUTPUT_DIR="$ROOT/data/output/$SECOND_BATCH_ID"
DB_PATH="$ROOT/data/aquafarm.sqlite3"

mkdir -p "$INPUT_DIR" "$OUTPUT_DIR" "$ROOT/data/output"

echo "== generate fixed-seed sample: seed=$SEED =="
python3 "$ROOT/scripts/generate_sample.py" --output-dir "$INPUT_DIR" --seed "$SEED"

echo "== run pipeline: batch=$BATCH_ID =="
python3 "$ROOT/run_pipeline.py" run \
  --input-dir "$INPUT_DIR" \
  --batch-id "$BATCH_ID" \
  --output-dir "$OUTPUT_DIR" \
  --db-path "$DB_PATH"

echo "== independent acceptance recomputation =="
python3 "$ROOT/scripts/acceptance_check.py" \
  --input-dir "$INPUT_DIR" \
  --output-dir "$OUTPUT_DIR" \
  --db-path "$DB_PATH"

echo "== repeat same batch to verify SQLite duplicate rejection =="
python3 "$ROOT/run_pipeline.py" run \
  --input-dir "$INPUT_DIR" \
  --batch-id "$BATCH_ID" \
  --output-dir "$REPEAT_OUTPUT_DIR" \
  --db-path "$DB_PATH" \
  | tee "$ROOT/data/output/${BATCH_ID}-duplicate-summary.json"

python3 "$ROOT/scripts/acceptance_check.py" \
  --input-dir "$INPUT_DIR" \
  --output-dir "$REPEAT_OUTPUT_DIR" \
  --db-path "$DB_PATH"

echo "== append a distinct historical batch: $SECOND_BATCH_ID =="
python3 "$ROOT/run_pipeline.py" run \
  --input-dir "$INPUT_DIR" \
  --batch-id "$SECOND_BATCH_ID" \
  --output-dir "$SECOND_OUTPUT_DIR" \
  --db-path "$DB_PATH" > /dev/null

python3 "$ROOT/scripts/acceptance_check.py" \
  --input-dir "$INPUT_DIR" \
  --output-dir "$SECOND_OUTPUT_DIR" \
  --db-path "$DB_PATH"

echo "== history comparison for S01 / SEG-S01-A =="
python3 "$ROOT/run_pipeline.py" history \
  --db-path "$DB_PATH" \
  --site S01 \
  --segment SEG-S01-A \
  --output-file "$OUTPUT_DIR/history_s01_seg_a.csv"

python3 "$ROOT/run_pipeline.py" history \
  --db-path "$DB_PATH" \
  --output-file "$OUTPUT_DIR/segment_history.csv"

echo "Demo complete."
echo "Inputs:  $INPUT_DIR"
echo "Outputs: $OUTPUT_DIR"
echo "Database: $DB_PATH"
echo "Byte-for-byte repeat check: bash $ROOT/scripts/reproducibility_check.sh"
