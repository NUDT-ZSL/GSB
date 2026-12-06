#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "[1/7] Running NumPy-only unit tests"
"$PYTHON_BIN" -m unittest discover -s tests -v

echo "[2/7] Running default review batch"
"$PYTHON_BIN" run_retrieval.py --config configs/default.json run

echo "[3/7] Running codebook v2 comparison batch"
"$PYTHON_BIN" run_retrieval.py --config configs/codebook_v2.json run

echo "[4/7] Recomputing v2 threshold verdict without re-encoding"
"$PYTHON_BIN" run_retrieval.py compare \
  --batch loan_batch_20261207_codebook_v2 \
  --relative-error-threshold 0.40

echo "[5/7] Comparing persisted codebooks and bucket groups"
"$PYTHON_BIN" run_retrieval.py compare-batches \
  --old loan_batch_20261207 \
  --new loan_batch_20261207_codebook_v2

echo "[6/7] Verifying fixed-seed determinism and reload"
"$PYTHON_BIN" run_retrieval.py --config configs/default.json verify

echo "[7/7] Cross-checking persisted artifacts"
"$PYTHON_BIN" scripts/validate_artifacts.py

echo "Acceptance pipeline completed. See outputs/acceptance_report.json, outputs/batch_comparisons/ and scripts/validate_artifacts.py"
