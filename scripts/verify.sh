#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m compileall -q delivery_kernel main.py tests
python3 -m pytest -q

python3 main.py demo \
  --scale smoke \
  --data-dir .bench/verify-data \
  --output .bench/verify-out \
  --seed 20261212

python3 main.py validate \
  --output .bench/verify-out \
  --input .bench/verify-data
