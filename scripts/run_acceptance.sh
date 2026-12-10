#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -x /usr/bin/g++-15 ]]; then
  CXX=/usr/bin/g++-15
else
  CXX="${CXX:-g++}"
fi

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER="$CXX"
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

python3 tools/gen_corpus.py --out artifacts/corpus
python3 tools/verify_acceptance.py \
  --report artifacts/runs/acceptance-report.json
