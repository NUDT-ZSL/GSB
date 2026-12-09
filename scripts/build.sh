#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX_BIN="${CXX:-}"
if [[ -n "$CXX_BIN" ]]; then
  if ! "$CXX_BIN" --version >/dev/null 2>&1; then
    CXX_BIN=""
  fi
fi

if [[ -z "$CXX_BIN" ]]; then
  for candidate in /usr/bin/g++ g++ clang++; do
    if command -v "$candidate" >/dev/null 2>&1 && \
       "$candidate" -std=c++17 -E -x c++ - </dev/null >/dev/null 2>&1; then
      CXX_BIN="$candidate"
      break
    fi
  done
fi

if [[ -z "$CXX_BIN" ]]; then
  echo "error: no working C++17 compiler found" >&2
  exit 1
fi

C_COMPILER="${CC:-/usr/bin/gcc}"
if [[ ! -x "$C_COMPILER" ]]; then
  C_COMPILER="${CXX_BIN/g++/gcc}"
fi

CMAKE_BIN="${CMAKE:-}"
if [[ -z "$CMAKE_BIN" ]]; then
  if command -v cmake >/dev/null 2>&1; then
    CMAKE_BIN=cmake
  elif [[ -x /home/liang/.local/bin/cmake ]]; then
    CMAKE_BIN=/home/liang/.local/bin/cmake
  else
    echo "error: cmake not found" >&2
    exit 1
  fi
fi

echo "Using C++ compiler: $CXX_BIN"
"$CXX_BIN" --version | head -1
echo "Using CMake: $CMAKE_BIN"
"$CMAKE_BIN" --version | head -1

"$CMAKE_BIN" -S "$ROOT" -B "$ROOT/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX_BIN" \
  -DCMAKE_C_COMPILER="$C_COMPILER"

"$CMAKE_BIN" --build "$ROOT/build" -j"$(nproc)"

ctest --test-dir "$ROOT/build" --output-on-failure
