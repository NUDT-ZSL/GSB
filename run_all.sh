#!/usr/bin/env bash
# One-command repeatable acceptance driver for the GSB frame-stream kernel.
# Builds the C++20 toolchain targets, generates the fixed-seed tier matrix,
# runs boundary/chunk conformance, benchmarks fast vs the shipped initial
# implementation, independently verifies every attribution, evaluates the
# performance gates and renders report/BENCHMARK_REPORT.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# The image may ship a broken `g++` wrapper earlier in PATH; prefer the system
# GCC 15 (C++20 capable) at /usr/bin.
export PATH="/usr/bin:/usr/local/bin:${PATH}"
CXX_BIN="${CXX:-/usr/bin/g++}"

echo "[run_all] building with ${CXX_BIN}"
make CXX="${CXX_BIN}" -j"$(nproc)"

exec python3 tools/run_benchmark.py "$@"
