#!/usr/bin/env bash
# One-command reproducible acceptance for gsb-channel.
# Builds the C++ engine, runs the unit/known-answer tests, regenerates the
# deterministic corpora, and executes the full acceptance matrix.
set -euo pipefail
cd "$(dirname "$0")/.."

# Prefer the shared Python with NumPy when present.
if [ -x /home/liang/.feedback/python-base/bin/python3 ]; then
  export PATH="/home/liang/.feedback/python-base/bin:$PATH"
fi

echo "== build =="
bash ./build.sh
make test

echo "== generate corpora (deterministic) =="
python3 tools/gen_corpus.py --only all

echo "== acceptance matrix =="
python3 tools/acceptance.py "$@"
