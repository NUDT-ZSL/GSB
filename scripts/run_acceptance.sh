#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CXX_COMPILER="${CXX:-/usr/bin/g++-15}"
SEED="${SEED:-20261210}"

if ! command -v cmake >/dev/null 2>&1; then
  for cmake_dir in \
    "${HOME}/.local/bin" \
    "/home/liang/.local/bin" \
    /home/liang/tools/cmake-3.30.5-linux-x86_64/bin; do
    if [ -x "${cmake_dir}/cmake" ]; then
      PATH="${cmake_dir}:${PATH}"
      export PATH
      break
    fi
  done
fi

PYTHON_BIN="${PYTHON:-python3}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  if [ -x /usr/bin/python3 ]; then
    PYTHON_BIN=/usr/bin/python3
  fi
fi

cmake -S "${ROOT}" -B "${ROOT}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="${CXX_COMPILER}"
cmake --build "${ROOT}/build" --parallel "$(nproc)"

"${ROOT}/build/segment_tests"
"${ROOT}/build/segment_ledger" gen-corpus "${ROOT}/artifacts/corpus" "${SEED}"

"${PYTHON_BIN}" "${ROOT}/tools/verify_acceptance.py" \
  --root "${ROOT}" \
  --report "${ROOT}/artifacts/runs/acceptance-report.json"
