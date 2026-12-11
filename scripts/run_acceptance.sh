#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX="${CXX:-/usr/bin/g++}"
GTEST_DIR="${GTEST_DIR:-/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu/cmake/GTest}"
PERF_REPS="${PERF_REPS:-7}"

CMAKE_ARGS=(
  -S .
  -B build
  -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_CXX_COMPILER="$CXX"
)
if [[ -d "$GTEST_DIR" ]]; then
  CMAKE_ARGS+=("-DGTest_DIR=$GTEST_DIR")
fi

cmake "${CMAKE_ARGS[@]}"
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
python3 tools/verify_acceptance.py \
  --cli build/ldf_cli \
  --report artifacts/runs/our-acceptance-report.json \
  --perf-reps "$PERF_REPS"

echo "Acceptance passed: artifacts/runs/our-acceptance-report.json"
