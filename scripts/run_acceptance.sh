#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

if ! command -v cmake >/dev/null 2>&1; then
  for cmake_dir in "${HOME}/.local/bin" "/home/liang/.local/bin" \
    "/home/liang/tools/cmake-3.30.5-linux-x86_64/bin"; do
    if [ -x "${cmake_dir}/cmake" ]; then
      PATH="${cmake_dir}:${PATH}"
      export PATH
      break
    fi
  done
fi

CXX_COMPILER="${CXX:-/usr/bin/g++}"
if [ ! -x "${CXX_COMPILER}" ]; then
  CXX_COMPILER="$(command -v g++)"
fi

GTEST_PREFIX=""
GTEST_CANDIDATES=(
  "${GTEST_PREFIX:-}"
  "${HOME}/.local/gtest-1.17"
  "/home/liang/.local/gtest-1.17"
  "/tmp/gtest-debs/extracted/usr"
  "${ROOT}/third_party/gtest"
)
for candidate in "${GTEST_CANDIDATES[@]}"; do
  [ -z "${candidate}" ] && continue
  if [ -f "${candidate}/lib/x86_64-linux-gnu/cmake/GTest/GTestConfig.cmake" ] || \
     [ -f "${candidate}/lib/cmake/GTest/GTestConfig.cmake" ]; then
    GTEST_PREFIX="${candidate}"
    break
  fi
done
CMAKE_PREFIX_ARGS=()
if [ -n "${GTEST_PREFIX}" ]; then
  CMAKE_PREFIX_ARGS=(-DCMAKE_PREFIX_PATH="${GTEST_PREFIX}")
  echo "Using GoogleTest prefix: ${GTEST_PREFIX}"
fi

cmake -S "${ROOT}" -B "${ROOT}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="${CXX_COMPILER}" \
  "${CMAKE_PREFIX_ARGS[@]}"
cmake --build "${ROOT}/build" --parallel "$(nproc)"

"${ROOT}/build/energy_tests"
if [ -x "${ROOT}/build/energy_gtest" ]; then
  "${ROOT}/build/energy_gtest"
fi
ctest --test-dir "${ROOT}/build" --output-on-failure

SEED="${SEED:-20261211}"
"${ROOT}/build/energy_ledger" generate-corpus \
  --out "${ROOT}/artifacts/corpus/standard" --seed "${SEED}"

"${ROOT}/build/energy_ledger" analyze \
  --ledger "${ROOT}/artifacts/corpus/standard/ledger.txt" \
  --out "${ROOT}/artifacts/runs/energy-report.json"

PYTHON_BIN="${PYTHON:-python3}"
"${PYTHON_BIN}" "${ROOT}/tools/verify_acceptance.py" \
  --root "${ROOT}" \
  --ledger "${ROOT}/artifacts/corpus/standard/ledger.txt" \
  --truth "${ROOT}/artifacts/corpus/standard/ground_truth.json" \
  --report "${ROOT}/artifacts/runs/energy-report.json" \
  --binary "${ROOT}/build/energy_ledger" \
  --verification-out "${ROOT}/artifacts/runs/acceptance-report.json"
