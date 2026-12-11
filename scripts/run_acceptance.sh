#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests -v
python3 -m termbatch acceptance \
  --root data \
  --out artifacts/acceptance \
  --widths 1 8 32 \
  --orders source ascending descending shards \
  --scales base triple \
  --shards 4

