#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export TMPDIR="${TMPDIR:-$ROOT/artifacts/tmp}"
mkdir -p "$TMPDIR" artifacts/runs artifacts/corpus

cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DNW_BUILD_TESTS=ON
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

python3 tools/generate_corpus.py \
  --spec config/nightwatch.fwspec \
  --out artifacts/corpus \
  --regular-lines 120000 \
  --extreme-lines 40000 \
  --scale1-lines 40000

python3 tools/verify_acceptance.py \
  --root "$ROOT" \
  --build build \
  --corpus artifacts/corpus \
  --out artifacts/runs
