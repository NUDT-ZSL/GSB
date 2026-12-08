#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${ROOT}/build"

CXX_COMPILER="${CXX:-}"
if [[ -z "${CXX_COMPILER}" ]]; then
    if command -v g++ >/dev/null 2>&1 && g++ -std=c++17 -x c++ -E - </dev/null >/dev/null 2>&1; then
        CXX_COMPILER="g++"
    else
        CXX_COMPILER="/usr/bin/g++"
    fi
fi

cmake -S "${ROOT}" -B "${BUILD_DIR}" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_COMPILER="${CXX_COMPILER}"
cmake --build "${BUILD_DIR}" -j"$(nproc)"
ctest --test-dir "${BUILD_DIR}" --output-on-failure

echo "Built ${BUILD_DIR}/puppet_cli and ${BUILD_DIR}/puppet_api_example"
