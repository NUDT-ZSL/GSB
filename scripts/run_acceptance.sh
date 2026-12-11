#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX_BIN="${CXX:-/usr/bin/g++}"
cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX_BIN"
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

python3 tools/generate_corpus.py \
  --out artifacts/corpus \
  --scales base triple
python3 tools/make_edge_corpus.py --out artifacts/edge
python3 tools/verify_acceptance.py \
  --root . \
  --corpus artifacts/corpus \
  --edge artifacts/edge \
  --out artifacts/acceptance
