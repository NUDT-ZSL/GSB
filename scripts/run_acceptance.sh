#!/usr/bin/env bash
# One-command verification for chessstream (GSB branch-tree streaming kernel).
# Configures, builds, runs the GoogleTest suite and the full-scale acceptance
# driver (which spawns isolated chess_bench children for perf/RSS gates and
# writes evidence under artifacts/runs).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD="${BUILD_DIR:-$ROOT/build}"

# The evaluation image may ship a stale ~/.local/bin/g++ wrapper pointing at a
# removed relay toolchain; prefer the system GCC 15 unless the caller overrides.
CXX_BIN="${CXX:-/usr/bin/g++}"
if [ ! -x "$CXX_BIN" ]; then CXX_BIN="g++"; fi

CMAKE_BIN="${CMAKE:-cmake}"
if [ -x /home/liang/tools/cmake-3.30.5-linux-x86_64/bin/cmake ]; then
  CMAKE_BIN=/home/liang/tools/cmake-3.30.5-linux-x86_64/bin/cmake
fi

echo "== configure ($CXX_BIN, $CMAKE_BIN) =="
"$CMAKE_BIN" -S "$ROOT" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX_BIN"

echo "== build =="
"$CMAKE_BIN" --build "$BUILD" -j "$(nproc)"

echo "== ctest (unit suite + full_acceptance) =="
"$CMAKE_BIN" --test-dir "$BUILD" --output-on-failure --timeout 900

echo "== acceptance report =="
cat "$ROOT/artifacts/runs/summary.txt"
echo
echo "report: $ROOT/artifacts/runs/acceptance-report.json"
