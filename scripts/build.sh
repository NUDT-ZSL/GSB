#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX="${CXX:-/usr/bin/g++}"
CXXFLAGS="${CXXFLAGS:--std=c++17 -O3 -Wall -Wextra -Wpedantic -I src}"

mkdir -p build
echo "[build] $CXX $CXXFLAGS"
$CXX $CXXFLAGS src/court_processor.cpp -o build/court-stream
$CXX $CXXFLAGS src/court_bench.cpp -o build/court-bench

echo "[build] smoke self-test"
./build/court-stream selftest

echo "[build] randomized cut equivalence test"
$CXX $CXXFLAGS tests/test_fuzz_cuts.cpp -o build/test_fuzz_cuts
./build/test_fuzz_cuts
