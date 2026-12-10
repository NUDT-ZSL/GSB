#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BUILD="$ROOT/build"
DATA="$ROOT/artifacts/data"
SMALL_DATA="$ROOT/artifacts/data_40k"
RUN="$ROOT/artifacts/run_120k"
REPEAT="$ROOT/artifacts/run_120k_repeat"
SMALL_RUN="$ROOT/artifacts/run_40k"
COVERAGE="$ROOT/artifacts/coverage_200.json"
ORACLE="$ROOT/artifacts/oracle_120k.json"
SMALL_ORACLE="$ROOT/artifacts/oracle_40k.json"
REPORT="$ROOT/artifacts/acceptance-report.json"

rm -rf "$DATA" "$SMALL_DATA" "$RUN" "$REPEAT" "$SMALL_RUN"
rm -f "$COVERAGE" "$ORACLE" "$SMALL_ORACLE" "$REPORT"

cmake -S "$ROOT" -B "$BUILD" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build "$BUILD" -j"$(nproc)"
ctest --test-dir "$BUILD" --output-on-failure

echo "[acceptance] generating 120k corpus and 40k scale corpus"
python3 tools/gen_corpus.py \
  --out "$DATA" \
  --trenches 120000 \
  --seed 20261211 \
  --coverage-experiments 200 \
  --coverage-sample 12000
python3 tools/gen_corpus.py \
  --out "$SMALL_DATA" \
  --trenches 40000 \
  --seed 20261212 \
  --coverage-experiments 5 \
  --coverage-sample 4000

echo "[acceptance] independent reference checks"
python3 tools/oracle.py \
  --frame "$DATA/frame.jsonl" \
  --truth "$DATA/truth.jsonl" \
  --reference "$DATA/reference.json" \
  --out "$ORACLE"
python3 tools/oracle.py \
  --frame "$SMALL_DATA/frame.jsonl" \
  --truth "$SMALL_DATA/truth.jsonl" \
  --reference "$SMALL_DATA/reference.json" \
  --out "$SMALL_ORACLE"

echo "[acceptance] 120k estimate, repeat, and 40k scale estimate"
"$BUILD/archaeodensity" estimate \
  --records "$DATA/trenches.jsonl" \
  --frame "$DATA/frame.jsonl" \
  --config "$DATA/config.json" \
  --reference "$DATA/reference.json" \
  --out "$RUN" \
  --bootstrap 200 \
  --seed 20261211
"$BUILD/archaeodensity" estimate \
  --records "$DATA/trenches.jsonl" \
  --frame "$DATA/frame.jsonl" \
  --config "$DATA/config.json" \
  --reference "$DATA/reference.json" \
  --out "$REPEAT" \
  --bootstrap 200 \
  --seed 20261211
"$BUILD/archaeodensity" estimate \
  --records "$SMALL_DATA/trenches.jsonl" \
  --frame "$SMALL_DATA/frame.jsonl" \
  --config "$SMALL_DATA/config.json" \
  --reference "$SMALL_DATA/reference.json" \
  --out "$SMALL_RUN" \
  --bootstrap 100 \
  --seed 20261212

echo "[acceptance] 200 repeated sampling experiments"
"$BUILD/archaeodensity" coverage \
  --records "$DATA/trenches.jsonl" \
  --frame "$DATA/frame.jsonl" \
  --config "$DATA/config.json" \
  --reference "$DATA/reference.json" \
  --out "$COVERAGE" \
  --experiments 200 \
  --sample-size 12000 \
  --bootstrap 200 \
  --seed 20261211

echo "[acceptance] verifying thresholds"
python3 tools/verify_acceptance.py \
  --data "$DATA" \
  --run "$RUN" \
  --repeat "$REPEAT" \
  --coverage "$COVERAGE" \
  --small-data "$SMALL_DATA" \
  --small-run "$SMALL_RUN" \
  --oracle "$ORACLE" \
  --small-oracle "$SMALL_ORACLE" \
  --out "$REPORT"

echo "[acceptance] report: $REPORT"
