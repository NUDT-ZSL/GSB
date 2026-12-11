#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure

python3 tools/verify_acceptance.py \
  --root "$ROOT" \
  --binary build/controlnet \
  --baseline artifacts/corpus/baseline.xml \
  --triple artifacts/corpus/triple.xml \
  --work artifacts/acceptance
