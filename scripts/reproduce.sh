#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
build_dir="${ROOT_BUILD_DIR:-${root}/build-make}"

if [[ ! -x "${build_dir}/gsb" ]]; then
    cmake -S "${root}" -B "${build_dir}" \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_CXX_COMPILER="${CXX_COMPILER:-/usr/bin/g++}"
    cmake --build "${build_dir}" -j "${JOBS:-8}"
fi

ctest --test-dir "${build_dir}" --output-on-failure
"${build_dir}/gsb" reproduce \
    --fixture-dir "${root}/artifacts/reproduction/fixture" \
    --out "${root}/artifacts/reproduction/runs" \
    --max-evidence "${MAX_EVIDENCE:-65536}"
