#!/usr/bin/env bash
# Generate the same fixed-seed sample twice, run the kernel twice, and verify
# that input files and result files are byte-for-byte identical.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SEED="${SEED:-20261205}"
BATCH_ID="${BATCH_ID:-REPRO-20261205}"
WORK="${WORK:-$ROOT/.repro}"

rm -rf "$WORK"
mkdir -p "$WORK/run1" "$WORK/run2"

for run in 1 2; do
  base="$WORK/run$run"
  echo "== reproducibility run $run =="
  python3 "$ROOT/scripts/generate_sample.py" \
    --output-dir "$base/input" \
    --seed "$SEED"
  python3 "$ROOT/run_pipeline.py" run \
    --input-dir "$base/input" \
    --batch-id "$BATCH_ID" \
    --output-dir "$base/output" \
    --db-path "$base/aquafarm.sqlite3" \
    > "$base/pipeline.stdout.json"
  python3 "$ROOT/scripts/acceptance_check.py" \
    --input-dir "$base/input" \
    --output-dir "$base/output" \
    --db-path "$base/aquafarm.sqlite3"
done

echo "== byte comparison: generated inputs =="
diff -ru "$WORK/run1/input" "$WORK/run2/input"

echo "== byte comparison: pipeline result files =="
diff -ru "$WORK/run1/output" "$WORK/run2/output"

echo "== byte comparison: captured CLI summaries =="
diff -u "$WORK/run1/pipeline.stdout.json" "$WORK/run2/pipeline.stdout.json"

(
  cd "$WORK/run1/input"
  find . -type f -print0 | sort -z | xargs -0 sha256sum
) > "$WORK/input-run1.sha256"
(
  cd "$WORK/run2/input"
  find . -type f -print0 | sort -z | xargs -0 sha256sum
) > "$WORK/input-run2.sha256"
diff -u "$WORK/input-run1.sha256" "$WORK/input-run2.sha256"

(
  cd "$WORK/run1/output"
  find . -type f -print0 | sort -z | xargs -0 sha256sum
) > "$WORK/output-run1.sha256"
(
  cd "$WORK/run2/output"
  find . -type f -print0 | sort -z | xargs -0 sha256sum
) > "$WORK/output-run2.sha256"
diff -u "$WORK/output-run1.sha256" "$WORK/output-run2.sha256"

echo "REPRODUCIBILITY OK: seed=$SEED batch=$BATCH_ID"
echo "Input SHA-256 manifest: $WORK/input-run1.sha256"
echo "Output SHA-256 manifest: $WORK/output-run1.sha256"
