#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
build_dir="${ROOT_BUILD_DIR:-${root}/build-make}"
fixture_dir="${root}/artifacts/bench-fixtures"

cleanup_fixtures() {
    if [[ "${KEEP_BENCH_FIXTURES:-0}" != "1" ]]; then
        find "${fixture_dir}" -type f -delete 2>/dev/null || true
        find "${fixture_dir}" -depth -type d -empty -delete 2>/dev/null || true
    fi
}
trap cleanup_fixtures EXIT

if [[ ! -x "${build_dir}/gsb" ]]; then
    cmake -S "${root}" -B "${build_dir}" \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_CXX_COMPILER="${CXX_COMPILER:-/usr/bin/g++}"
    cmake --build "${build_dir}" -j "${JOBS:-8}"
fi

"${build_dir}/gsb" generate \
    --out "${fixture_dir}/lanes12" --seed 20261207 --streams 12 --docs-per-stream 4320
"${build_dir}/gsb" generate \
    --out "${fixture_dir}/lanes4" --seed 20261207 --streams 4 --docs-per-stream 12960
"${build_dir}/gsb" generate \
    --out "${fixture_dir}/scale12" --seed 20261207 --streams 12 --docs-per-stream 12960

"${build_dir}/gsb" bench \
    --fixture-12 "${fixture_dir}/lanes12" \
    --fixture-4 "${fixture_dir}/lanes4" \
    --fixture-scale "${fixture_dir}/scale12" \
    --chunk-seed 1111 \
    --out "${root}/artifacts/benchmark-24m.json"
