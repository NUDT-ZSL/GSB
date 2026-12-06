#!/usr/bin/env bash
# End-to-end acceptance for the rigcheck local diagnosis program.
# Runs on Linux/WSL with Python 3 and only needs NumPy + Pillow.
set -euo pipefail

cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

echo "==> Checking Python dependencies (NumPy, Pillow)"
if ! "$PYTHON" -c "import numpy, PIL" 2>/dev/null; then
    "$PYTHON" -m pip install -r requirements.txt
fi

SEED="${SEED:-20261206}"

echo "==> [1/5] Generating deterministic sample dataset (seed=$SEED)"
"$PYTHON" -m rigcheck generate --out samples --seed "$SEED"

echo "==> [2/5] Validating inputs and writing the input manifest"
"$PYTHON" -m rigcheck validate --data samples --out output/validate

echo "==> [3/5] Two independent full runs + byte-for-byte output comparison"
rm -rf output/run1 output/run2
"$PYTHON" -m rigcheck run --data samples --out output/run1
"$PYTHON" -m rigcheck run --data samples --out output/run2
if diff -r output/run1 output/run2 >/dev/null; then
    echo "DETERMINISM OK: output/run1 and output/run2 are identical"
else
    echo "DETERMINISM FAIL: outputs differ" >&2
    diff -r output/run1 output/run2 | head -40 >&2 || true
    exit 1
fi

echo "==> [4/5] Single-segment correction + incremental recompute demo"
"$PYTHON" -m rigcheck make-correction --data samples --segment seg_marker_bad
rm -rf output/incr_demo
cp -r output/run1 output/incr_demo
"$PYTHON" -m rigcheck recompute-segment --data samples --out output/incr_demo \
    --segment seg_marker_bad --markers samples/markers/corrected/seg_marker_bad.csv

echo "==> [5/5] Full acceptance suite (IK, interpolation, hits, incremental, views)"
"$PYTHON" -m rigcheck verify --report output/acceptance_report.json

echo
echo "All acceptance steps completed. Key artifacts:"
echo "  samples/                         generated deterministic dataset"
echo "  output/run1/report.json         full diagnosis report"
echo "  output/run1/segments/*/views/   diagnostic PNG views"
echo "  output/acceptance_report.json    structured acceptance results"
