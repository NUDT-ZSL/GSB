#!/usr/bin/env bash
# One-command build + deterministic corpus + independent oracle + kernel runs
# + resource/scaling measurements + full threshold verification.
# Success ends with "ACCEPTANCE ALL CHECKS PASSED" and writes
# artifacts/acceptance-report.json.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-python3}"
CXX="${CXX:-/usr/bin/g++}"
BUILD="$ROOT/build"
ART="$ROOT/artifacts"
STD="$ART/corpus/std"
SCALE="$ART/corpus/scale3"
ALT="$ART/corpus/seedalt"
RUN="$ART/run"
MEASURE="$ART/measure"
mkdir -p "$MEASURE" "$RUN"

echo "== [1/8] configure, build and run CTest =="
cmake -S "$ROOT" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="$CXX" >/dev/null
cmake --build "$BUILD" -j"$(nproc)"
ctest --test-dir "$BUILD" --output-on-failure 2>&1 | tee "$ART/ctest.log"

echo "== [2/8] generate deterministic corpora (std / 3x scale / alternate seed) =="
rm -rf "$STD" "$SCALE" "$ALT" \
  "$RUN/std" "$RUN/std_repeat" "$RUN/scale" "$RUN/seedalt" \
  "$RUN/std_round0" "$RUN/scale_round0" \
  "$RUN/file_a.jsonl" "$RUN/file_b.jsonl" \
  "$MEASURE/std_round0.json" "$MEASURE/scale_round0.json" \
  "$ART/acceptance-report.json"
"$PY" tools/gen_corpus.py --out "$STD" --seed 20261211 --name msmatch-std
"$PY" tools/gen_corpus.py --out "$SCALE" --seed 20261211 --name msmatch-scale3 \
  --samples-per-batch 288
"$PY" tools/gen_corpus.py --out "$ALT" --seed 20261212 --name msmatch-seedalt

echo "== [3/8] run independent Python reference oracle =="
"$PY" tools/oracle.py --data "$STD"
"$PY" tools/oracle.py --data "$SCALE"
"$PY" tools/oracle.py --data "$ALT"

BIN="$BUILD/msmatch"

echo "== [4/8] kernel full-season runs (std, byte-repeat, 3x scale, alternate seed) =="
"$BIN" analyze --dataset "$STD" --out "$RUN/std" --jobs 0
"$BIN" analyze --dataset "$STD" --out "$RUN/std_repeat" --jobs 0
"$BIN" analyze --dataset "$SCALE" --out "$RUN/scale" --jobs 0
"$BIN" analyze --dataset "$ALT" --out "$RUN/seedalt" --jobs 0

echo "== [5/8] same peak file + same config twice (single-file byte equality) =="
SINGLE="$STD/peaks/B008/round_0.peak.tsv"
"$BIN" match-file --peaks "$SINGLE" --candidates "$STD/candidates.tsv" \
  --config "$STD/config.json" --out "$RUN/file_a.jsonl" --batch-id B008 --round 0
"$BIN" match-file --peaks "$SINGLE" --candidates "$STD/candidates.tsv" \
  --config "$STD/config.json" --out "$RUN/file_b.jsonl" --batch-id B008 --round 0
cmp "$RUN/file_a.jsonl" "$RUN/file_b.jsonl"
echo "single-file repeat: byte-identical"

echo "== [6/8] independent wall-time / peak-RSS measurements (one round, all batches) =="
"$PY" tools/measure.py --reps 5 --out "$MEASURE/std_round0.json" -- \
  "$BIN" analyze --dataset "$STD" --out "$RUN/std_round0" --only-round 0 --jobs 0
"$PY" tools/measure.py --reps 3 --out "$MEASURE/scale_round0.json" -- \
  "$BIN" analyze --dataset "$SCALE" --out "$RUN/scale_round0" --only-round 0 --jobs 0

echo "== [7/8] archive query smoke evidence =="
"$BIN" query --archive "$RUN/std/archive" --batch B008 --sample B008-S009 | head -42

echo "== [8/8] verify every acceptance threshold =="
"$PY" tools/verify_acceptance.py \
  --std-data "$STD" --std-run "$RUN/std" --std-repeat "$RUN/std_repeat" \
  --std-measure "$MEASURE/std_round0.json" \
  --scale-data "$SCALE" --scale-run "$RUN/scale" --scale-measure "$MEASURE/scale_round0.json" \
  --alt-data "$ALT" --alt-run "$RUN/seedalt" \
  --file-a "$RUN/file_a.jsonl" --file-b "$RUN/file_b.jsonl" \
  --binary "$BIN" --ctest-log "$ART/ctest.log" \
  --out "$ART/acceptance-report.json"

echo "ACCEPTANCE ALL CHECKS PASSED"
