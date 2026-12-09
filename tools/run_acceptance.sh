#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CC_BIN="${CC:-/usr/bin/gcc}"
if ! command -v "$CC_BIN" >/dev/null 2>&1 || ! "$CC_BIN" --version >/dev/null 2>&1; then
  CC_BIN="gcc"
fi

echo "[1/7] Building C11 kernel with $CC_BIN"
make CC="$CC_BIN" clean all

echo "[2/7] Generating deterministic corpus (3000 benchmark batches)"
python3 tools/generate_corpus.py \
  --root corpus \
  --seed 20261209 \
  --bench-batches 3000 \
  --bench-segments 512 \
  --marker-rate 0.18 \
  --extreme-batches 300 \
  --extreme-segments 512

mkdir -p reports/bench reports/validation reports/acceptance

echo "[3/7] Comparing every batch with independent Python reference"
python3 tools/validate.py \
  --manifest corpus/correctness-manifest.txt \
  --manifest corpus/bench/manifest.txt \
  --binary build/ttsubtitle \
  --workdir reports/validation \
  --ledger-check corpus/edge/revisions-cancels.jsonl \
  --ledger reports/acceptance/ledger.jsonl \
  --repeat corpus/edge/same-time-tie.jsonl

echo "[4/7] Running 3000-batch fast and naive benchmarks"
./build/tt_bench run \
  --manifest corpus/bench/manifest.txt \
  --timings reports/bench/timings-fast.jsonl \
  --mode fast --warmup 32 --count 3000 \
  | tee reports/bench/run-fast.json
./build/tt_bench run \
  --manifest corpus/bench/manifest.txt \
  --timings reports/bench/timings-naive.jsonl \
  --mode naive --warmup 32 --count 3000 \
  | tee reports/bench/run-naive.json

echo "[5/7] Running 3000 repeated fixed-batch consistency calls"
./build/tt_bench repeat \
  --input corpus/edge/same-time-tie.jsonl \
  --count 3000 \
  --timings reports/bench/repeat-timings.jsonl \
  | tee reports/bench/repeat.json

echo "[6/7] Running extreme distributions and memory scale probes"
./build/tt_bench run \
  --manifest corpus/extreme/rev40-manifest.txt \
  --timings reports/bench/timings-rev40.jsonl \
  --mode fast --warmup 8 --count 300 \
  | tee reports/bench/run-rev40.json
./build/tt_bench run \
  --manifest corpus/extreme/maxrun64-manifest.txt \
  --timings reports/bench/timings-maxrun.jsonl \
  --mode fast --warmup 8 --count 300 \
  | tee reports/bench/run-maxrun.json
cp reports/bench/run-fast.json reports/bench/mem-base.json
./build/tt_bench run \
  --manifest corpus/bench/manifest.txt \
  --timings reports/bench/mem-4x-timings.jsonl \
  --mode fast --warmup 32 --count 12000 --cycle \
  | tee reports/bench/mem-4x.json
./build/tt_bench run \
  --manifest corpus/scale/base-manifest.txt \
  --timings reports/bench/mem-large-base-timings.jsonl \
  --mode fast --warmup 1 --count 1 \
  | tee reports/bench/mem-large-base.json
./build/tt_bench run \
  --manifest corpus/scale/scale4-manifest.txt \
  --timings reports/bench/mem-large-timings.jsonl \
  --mode fast --warmup 1 --count 1 \
  | tee reports/bench/mem-large.json

echo "[7/7] Evaluating gates"
python3 tools/analyze.py
echo "Acceptance report: reports/acceptance.json"
echo "Human report: reports/acceptance.md"
