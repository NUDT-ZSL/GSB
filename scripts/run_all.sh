#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX_BIN="${CXX:-/usr/bin/g++}"
TIER="${TIER:-${1:-full}}"

cmake -S . -B build -DCMAKE_CXX_COMPILER="$CXX_BIN" -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
python3 tools/subtitle_codec.py --out workloads/generated
python3 tools/run_acceptance.py --tier "$TIER"
