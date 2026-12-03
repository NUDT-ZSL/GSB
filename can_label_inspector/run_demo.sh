#!/usr/bin/env bash
# Generate the fixed-seed sample set, run full inspection + ground-truth
# evaluation and determinism checks, and fail if any acceptance check fails.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
"$PYTHON" -m can_label.cli demo \
  --config configs/sample_generation.json \
  --out-dir output \
  --fail-on-check
