#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT}"

mkdir -p .tmp artifacts/final
export TMPDIR="${ROOT}/.tmp"

CXX="${CXX:-/usr/bin/g++}"
CMAKE_BIN="${CMAKE:-/home/liang/.local/bin/cmake}"
if [[ ! -x "${CMAKE_BIN}" ]]; then
  CMAKE_BIN="$(command -v cmake)"
fi
export PATH="$(dirname "${CMAKE_BIN}"):${PATH}"
CTEST_BIN="${CTEST:-ctest}"
PYTHON_BIN="${PYTHON:-python3}"

GTEST_PREFIX_ARGS=()
if [[ -d "/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu/cmake/GTest" ]]; then
  GTEST_PREFIX_ARGS+=( "-DCMAKE_PREFIX_PATH=/home/liang/.local/gtest-1.17" )
fi

echo "== [1/8] configure and build =="
"${CMAKE_BIN}" -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="${CXX}" \
  "${GTEST_PREFIX_ARGS[@]}" \
  > .tmp/acceptance-cmake-config.log 2>&1
"${CMAKE_BIN}" --build build -j"$(nproc)" > .tmp/acceptance-cmake-build.log 2>&1

echo "== [2/8] CTest =="
"${CTEST_BIN}" --test-dir build --output-on-failure

BIN="./build/sectorledger"
ACC="artifacts/acceptance"
OUT="artifacts/final"
mkdir -p "${OUT}"

echo "== [3/8] base 800,150-point review against independent reference =="
"${BIN}" review \
  --definition "${ACC}/corpus/base/definition.json" \
  --points "${ACC}/corpus/base/points.jsonl" \
  --reference "${ACC}/corpus/base/reference.jsonl" \
  --out "${OUT}/base-run" \
  --threads "${BASE_THREADS:-8}" \
  --chunk-size 65536 \
  --batch-label base-full-800k \
  --split-label whole-file-v1 \
  --submission-order input-seed-20261211 \
  > "${OUT}/base-review.log" 2> "${OUT}/base-review.stderr.log"
cat "${OUT}/base-review.log"

echo "== [4/8] six required edge cases =="
for case_name in empty single same_direction same_boundary overlap_zero sectors_4096; do
  echo "-- edge: ${case_name}"
  "${BIN}" review \
    --definition "${ACC}/edge/${case_name}/definition.json" \
    --points "${ACC}/edge/${case_name}/points.jsonl" \
    --reference "${ACC}/edge/${case_name}/reference.jsonl" \
    --out "${OUT}/edge/${case_name}" \
    --threads 1 \
    --chunk-size 65536 \
    --batch-label "edge-${case_name}" \
    --split-label edge-suite-v1 \
    --submission-order fixed \
    > "${OUT}/edge-${case_name}.log" 2> "${OUT}/edge-${case_name}.stderr.log"
  cat "${OUT}/edge-${case_name}.log"
done

echo "== [5/8] split and out-of-order replay =="
for scheme in contiguous_shuffled interleaved_shuffled; do
  echo "-- replay: ${scheme}"
  "${BIN}" replay \
    --definition "${ACC}/corpus/base/definition.json" \
    --manifest "${ACC}/corpus/base/split_${scheme}.json" \
    --out "${OUT}/replay-${scheme}" \
    --threads "${REPLAY_THREADS:-8}" \
    > "${OUT}/replay-${scheme}.log" 2> "${OUT}/replay-${scheme}.stderr.log"
  "${PYTHON_BIN}" -c 'import json,sys; o=json.load(open(sys.argv[1])); print(json.dumps({k:o[k] for k in ["split_label","batch_count","total_points","boundary_hit_points","overlap_hit_points","sector_count_sum","count_sum_equals_points"]},ensure_ascii=False))' \
    "${OUT}/replay-${scheme}/replay_summary.json"
done

echo "== [6/8] single-point lookup =="
"${BIN}" query \
  --definition "${ACC}/corpus/base/definition.json" \
  --points "${ACC}/corpus/base/points.jsonl" \
  --point-id P0000000001 \
  > "${OUT}/query-P0000000001.json"
cat "${OUT}/query-P0000000001.json"

echo "== [7/8] 500-batch performance and 1x/4x memory =="
"${BIN}" bench \
  --definition "${ACC}/corpus/base/definition.json" \
  --batches 500 \
  --warmup-batches 20 \
  --points-per-batch 200000 \
  --threads "${BENCH_THREADS:-8}" \
  --profile standard \
  --seed 20261211 \
  --out "${OUT}/bench-standard.json" \
  > "${OUT}/bench-standard.log" 2> "${OUT}/bench-standard.stderr.log"
cat "${OUT}/bench-standard.log"

"${BIN}" stream-memory \
  --definition "${ACC}/corpus/base/definition.json" \
  --input "${ACC}/memory/base.spt" \
  --chunk-size 65536 \
  --threads 1 \
  --out "${OUT}/memory-base.json" \
  > "${OUT}/memory-base.log" 2> "${OUT}/memory-base.stderr.log"
cat "${OUT}/memory-base.log"

"${BIN}" stream-memory \
  --definition "${ACC}/corpus/base/definition.json" \
  --input "${ACC}/memory/scale4.spt" \
  --chunk-size 65536 \
  --threads 1 \
  --out "${OUT}/memory-scale4.json" \
  > "${OUT}/memory-scale4.log" 2> "${OUT}/memory-scale4.stderr.log"
cat "${OUT}/memory-scale4.log"

echo "== [8/8] independent Python verification =="
"${PYTHON_BIN}" tools/verify_acceptance.py \
  --root "${ROOT}" \
  --report "${OUT}/acceptance-report.json"

echo "ACCEPTANCE_OK ${OUT}/acceptance-report.json"
