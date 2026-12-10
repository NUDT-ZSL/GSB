#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p "$ROOT/.tmp"
export TMPDIR="$ROOT/.tmp"

CXX_BIN="${CXX:-/usr/bin/c++}"
if [[ ! -x "$CXX_BIN" && -x /usr/bin/g++-15 ]]; then
  CXX_BIN=/usr/bin/g++-15
fi

cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX_BIN"
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure

if [[ "${ACCEPTANCE_REUSE_CORPUS:-0}" != "1" ]]; then
  cmake -E remove_directory artifacts/corpus
  python3 tools/gen_corpus.py --out artifacts/corpus
fi

ARGS=(
  --root "$ROOT"
  --binary "$ROOT/build/wxarchive"
  --corpus "$ROOT/artifacts/corpus"
  --report "$ROOT/artifacts/runs/acceptance-report.json"
)
if [[ "${ACCEPTANCE_QUICK:-0}" == "1" ]]; then
  ARGS+=(--quick)
fi

python3 tools/verify_acceptance.py "${ARGS[@]}"
