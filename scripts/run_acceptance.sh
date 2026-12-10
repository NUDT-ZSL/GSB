#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX_COMPILER="${CXX:-/usr/bin/g++-15}"
if [[ ! -x "$CXX_COMPILER" ]]; then
    CXX_COMPILER="${CXX:-g++}"
fi

if ! command -v cmake >/dev/null 2>&1; then
    for cmake_dir in \
        /home/liang/tools/cmake-3.30.5-linux-x86_64/bin \
        /home/liang/.local/bin \
        /usr/local/bin; do
        if [[ -x "${cmake_dir}/cmake" ]]; then
            PATH="${cmake_dir}:${PATH}"
            export PATH
            break
        fi
    done
fi

PYTHON_BIN="${PYTHON:-python3}"

echo "[1/4] Configuring C++17 Release build with ${CXX_COMPILER}"
cmake -S "$ROOT" -B "$ROOT/build" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_COMPILER="${CXX_COMPILER}"

echo "[2/4] Building native kernel, tests and benchmark"
cmake --build "$ROOT/build" --parallel "$(nproc)"

echo "[3/4] Running native unit tests"
"$ROOT/build/interval-tests"

echo "[4/4] Running independent oracle, reconciliation, fault injection and performance gates"
VERIFY_ARGS=(
    --root "$ROOT"
    --build "$ROOT/build"
    --artifacts "$ROOT/artifacts"
    --bench-batches "${IVK_BENCH_BATCHES:-2000}"
    --scale-batches "${IVK_SCALE_BATCHES:-64}"
    --threads "${IVK_BASELINE_THREADS:-2}"
    --scale-threads "${IVK_SCALE_THREADS:-8}"
)
if [[ "${IVK_SKIP_BENCH:-0}" == "1" ]]; then
    VERIFY_ARGS+=(--skip-bench)
fi
"${PYTHON_BIN}" "$ROOT/tools/verify_acceptance.py" "${VERIFY_ARGS[@]}"

echo "ACCEPTANCE PASS: $ROOT/artifacts/runs/acceptance-report.json"
