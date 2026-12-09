#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$ROOT/build"

if [[ -n "${CXX:-}" ]]; then
  COMPILER="$CXX"
elif [[ -x /usr/bin/g++ ]]; then
  COMPILER="/usr/bin/g++"
else
  COMPILER="g++"
fi

"$COMPILER" -std=c++17 -O2 -Wall -Wextra -Wpedantic \
  -I"$ROOT/src" \
  "$ROOT/src/main.cpp" \
  -o "$ROOT/build/vib_audit"

echo "built $ROOT/build/vib_audit with $COMPILER"
