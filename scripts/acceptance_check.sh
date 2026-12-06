#!/usr/bin/env bash
set -euo pipefail

# Reproducible local acceptance workflow for the DNS rollout toolkit.
# Uses only the Python standard library.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

PYTHON_BIN="${PYTHON:-python3}"
SEED="${SEED:-20261207}"

echo "== Python version =="
"${PYTHON_BIN}" --version

echo "== Compile standard-library-only package =="
"${PYTHON_BIN}" -m compileall -q dns_rollout main.py

echo "== Generate deterministic sample (seed=${SEED}) =="
"${PYTHON_BIN}" main.py generate --out data/sample --seed "${SEED}" --releases 2

echo "== Run loading, correlation, causality, decision and persistence =="
"${PYTHON_BIN}" main.py analyze \
  --input data/sample \
  --output output/latest \
  --store review_store

echo "== Run automated acceptance tests =="
"${PYTHON_BIN}" -m unittest discover -s tests -v

echo "== Replay rollback evidence for R1/B01 =="
"${PYTHON_BIN}" main.py replay \
  --store review_store \
  --service dns-resolution \
  --batch B01 \
  --release R1

echo "== Check consistency from versioned review store =="
"${PYTHON_BIN}" main.py consistency \
  --store review_store \
  --service dns-resolution

echo "Acceptance workflow completed."
