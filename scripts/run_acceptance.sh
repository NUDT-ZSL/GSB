#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${BUILD_DIR:-${ROOT}/build}"
FIXTURE_DIR="${FIXTURE_DIR:-${ROOT}/fixtures}"
BUILD_TYPE="${BUILD_TYPE:-Release}"
CMAKE_BIN="${CMAKE_BIN:-cmake}"
CXX_BIN="${CXX_BIN:-${CXX:-c++}}"

export TMPDIR="${TMPDIR:-${ROOT}/.tmp}"
mkdir -p "${TMPDIR}"

if ! "${CXX_BIN}" --version >/dev/null 2>&1; then
    if /usr/bin/c++ --version >/dev/null 2>&1; then
        CXX_BIN=/usr/bin/c++
    else
        echo "no working C++ compiler found" >&2
        exit 2
    fi
fi

"${CMAKE_BIN}" -S "${ROOT}" -B "${BUILD_DIR}" \
    -DCMAKE_BUILD_TYPE="${BUILD_TYPE}" \
    -DCMAKE_CXX_COMPILER="${CXX_BIN}" \
    -DGSB_BUILD_TESTS=ON
"${CMAKE_BIN}" --build "${BUILD_DIR}" -j "${JOBS:-$(nproc)}"

mkdir -p "${FIXTURE_DIR}"
"${BUILD_DIR}/gsb_generate_fixtures" --out "${FIXTURE_DIR}" --profile all

MAIN_CONFIG="${FIXTURE_DIR}/main/campaign.ini"
BASELINE_OUT="${FIXTURE_DIR}/main/baseline.json"
BASELINE_LOG="${FIXTURE_DIR}/main/baseline.stdout"

echo "== sequential baseline =="
"${BUILD_DIR}/gsb_sequential_baseline" \
    --config "${MAIN_CONFIG}" \
    --output "${BASELINE_OUT}" | tee "${BASELINE_LOG}"
BASELINE_MS="$(sed -n 's/.*elapsed_ms=\([0-9][0-9.]*\).*/\1/p' "${BASELINE_LOG}" | tail -n 1)"
if [[ -z "${BASELINE_MS}" ]]; then
    echo "failed to read baseline elapsed_ms" >&2
    exit 2
fi

echo "== compensated batch =="
"${BUILD_DIR}/gsb_compensate" \
    --config "${MAIN_CONFIG}" \
    --baseline-time-ms "${BASELINE_MS}" \
    --require-publish

echo "== edge-input classification =="
EDGE_CONFIG="${FIXTURE_DIR}/edge/campaign.ini"
"${BUILD_DIR}/gsb_compensate" --config "${EDGE_CONFIG}"

ALL_SATURATED_CONFIG="${FIXTURE_DIR}/edge/all_saturated_campaign.ini"
"${BUILD_DIR}/gsb_compensate" --config "${ALL_SATURATED_CONFIG}"

echo "== unit and end-to-end tests =="
ctest --test-dir "${BUILD_DIR}" --output-on-failure

echo "acceptance PASS"
