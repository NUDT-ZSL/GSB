#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CXX_COMPILER="${CXX:-/usr/bin/g++}"
BUILD_DIR="${BUILD_DIR:-${ROOT}/build}"
PERF_ROUNDS="${PERF_ROUNDS:-3}"
SEED="${SEED:-20261211}"
REAL_HOME="$(getent passwd "$(id -u)" 2>/dev/null | cut -d: -f6 || true)"
GTEST_ROOT="${GTEST_ROOT:-${REAL_HOME:-/home/liang}/.local/gtest-1.17}"

if ! command -v cmake >/dev/null 2>&1; then
    for candidate in "${HOME}/.local/bin/cmake" /home/liang/.local/bin/cmake /usr/local/bin/cmake; do
        if [ -x "${candidate}" ]; then
            export PATH="$(dirname "${candidate}"):${PATH}"
            break
        fi
    done
fi

cmake -S "${ROOT}" -B "${BUILD_DIR}" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_COMPILER="${CXX_COMPILER}" \
    -DGTEST_ROOT="${GTEST_ROOT}"
cmake --build "${BUILD_DIR}" --parallel "$(nproc)"
ctest --test-dir "${BUILD_DIR}" --output-on-failure

python3 "${ROOT}/tools/generate_corpus.py" \
    --root "${ROOT}/artifacts/corpus" \
    --seed "${SEED}" \
    --base-per-station=140000 \
    --large-multiplier=4

python3 "${ROOT}/tools/verify_acceptance.py" \
    --root "${ROOT}" \
    --exe "${BUILD_DIR}/embroidery_review" \
    --corpus "${ROOT}/artifacts/corpus" \
    --work "${ROOT}/artifacts/acceptance" \
    --perf-rounds "${PERF_ROUNDS}"
