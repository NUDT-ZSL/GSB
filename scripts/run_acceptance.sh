#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

mkdir -p .build-tmp/cc artifacts/acceptance/logs work/acceptance
export TMPDIR="$ROOT/.build-tmp/cc"

CXX_COMPILER="${CXX:-/usr/bin/g++-15}"
if [[ ! -x "$CXX_COMPILER" ]]; then
    CXX_COMPILER="$(command -v g++)"
fi

CMAKE_GTEST_ARGS=()
if [[ -d "/tmp/gtest-local/usr/lib/x86_64-linux-gnu/cmake/GTest" ]]; then
    CMAKE_GTEST_ARGS=("-DCMAKE_PREFIX_PATH=/tmp/gtest-local/usr")
fi

cmake -S "$ROOT" -B "$ROOT/build" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_COMPILER="$CXX_COMPILER" \
    "${CMAKE_GTEST_ARGS[@]}"

cmake --build "$ROOT/build" --parallel "$(nproc)"
ctest --test-dir "$ROOT/build" --output-on-failure

python3 "$ROOT/tools/verify_acceptance.py"
