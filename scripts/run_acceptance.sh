#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++ >/dev/null
cmake --build build --parallel "$(nproc)" >/dev/null
ctest --test-dir build --output-on-failure

python3 tools/generate_dataset.py --out artifacts/corpus
python3 tools/verify_acceptance.py --root "$ROOT"
