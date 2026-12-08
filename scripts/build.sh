#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -z "${CXX:-}" ]; then
    if [ -x /usr/bin/g++ ]; then
        CXX=/usr/bin/g++
    elif command -v g++ >/dev/null 2>&1; then
        CXX=g++
    else
        echo "error: no C++17 compiler found" >&2
        exit 1
    fi
fi

CMAKE_ARGS=(-S "$ROOT" -B "$ROOT/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER="$CXX")
if [ -n "${CC:-}" ]; then
    CMAKE_ARGS+=(-DCMAKE_C_COMPILER="$CC")
fi

cmake "${CMAKE_ARGS[@]}"
cmake --build "$ROOT/build" --parallel "$(nproc)"

echo "Built $ROOT/build/gsb_tool and $ROOT/build/gsb_example with $CXX"
