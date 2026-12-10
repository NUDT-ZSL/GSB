#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CMAKE_BIN="${CMAKE:-cmake}"
if ! command -v "$CMAKE_BIN" >/dev/null 2>&1 && [ -x /home/liang/tools/cmake-3.30.5-linux-x86_64/bin/cmake ]; then
  CMAKE_BIN=/home/liang/tools/cmake-3.30.5-linux-x86_64/bin/cmake
fi

CXX_COMPILER="${CXX:-/usr/bin/g++}"
CMAKE_PREFIX_ARGS=()
if [ -d /tmp/gtest-local/usr/lib/cmake/GTest ]; then
  CMAKE_PREFIX_ARGS+=(-DCMAKE_PREFIX_PATH=/tmp/gtest-local/usr)
fi

"$CMAKE_BIN" -S "$ROOT" -B "$ROOT/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DNIGHTPATROL_NATIVE=ON \
  -DCMAKE_CXX_COMPILER="$CXX_COMPILER" \
  "${CMAKE_PREFIX_ARGS[@]}"
"$CMAKE_BIN" --build "$ROOT/build" -j"$(nproc)"
CTEST_BIN="${CTEST:-ctest}"
if ! command -v "$CTEST_BIN" >/dev/null 2>&1 && [ -x /home/liang/tools/cmake-3.30.5-linux-x86_64/bin/ctest ]; then
  CTEST_BIN=/home/liang/tools/cmake-3.30.5-linux-x86_64/bin/ctest
fi
"$CTEST_BIN" --test-dir "$ROOT/build" --output-on-failure

python3 "$ROOT/tools/generate_corpus.py" --out "$ROOT/artifacts/corpus" --seed 20261211
python3 "$ROOT/tools/verify_acceptance.py" \
  --root "$ROOT" \
  --corpus artifacts/corpus \
  --build build \
  --out artifacts/runs
