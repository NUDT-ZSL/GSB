#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CMAKE_BIN="${CMAKE:-cmake}"
C_COMPILER="${CC:-/usr/bin/gcc}"
CXX_COMPILER="${CXX:-/usr/bin/g++}"

"${CMAKE_BIN}" -S "${ROOT}" -B "${ROOT}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_COMPILER="${C_COMPILER}" \
  -DCMAKE_CXX_COMPILER="${CXX_COMPILER}"

"${CMAKE_BIN}" --build "${ROOT}/build" -j"$(nproc)"
ctest --test-dir "${ROOT}/build" --output-on-failure
