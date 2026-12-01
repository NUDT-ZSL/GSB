#!/usr/bin/env bash
# Canonical reproducible acceptance workflow:
#   1. generate fixed-seed samples into ./samples
#   2. run the kernel into ./outputs/run1
#   3. verify truth error, order labels, reference cross-check and snapshot E_SNAP
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON_BIN="${PYTHON:-python3}"

"$PYTHON_BIN" -m brushdepth.cli all \
  --samples-dir samples \
  --out outputs/run1 \
  --seed "${SEED:-20261202}"

echo
echo "Acceptance report: outputs/run1/acceptance.json"
echo "Per-sample artefacts: outputs/run1/<sample_id>/"
echo "Snapshots:            outputs/run1/snapshots/<sample_id>/<hole_id>.json"
