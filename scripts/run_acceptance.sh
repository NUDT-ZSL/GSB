#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

BUILD_DIR="$ROOT_DIR/build/acceptance"
RECORD_DIR="$ROOT_DIR/benchmarks"
mkdir -p "$BUILD_DIR" "$RECORD_DIR"

echo "[1/6] Building C++17 kernel and tools..."
make all
./bin/test_kernel

SCALES=("small:80000" "medium:90000" "large:100000" "xlarge:120000")

for entry in "${SCALES[@]}"; do
  name="${entry%%:*}"
  point_count="${entry##*:}"
  echo "[2/6] Generating fixed-seed dataset for ${name} (${point_count} points)..."
  ./bin/landscape-generate \
    --scale "$name" \
    --latency-count 50000 \
    --points "$BUILD_DIR/points-$name.tsv" \
    --queries "$BUILD_DIR/queries-$name.tsv" \
    --latency-queries "$BUILD_DIR/latency-$name.tsv" \
    --manifest "$BUILD_DIR/manifest-$name.json"

  echo "[3/6] Running independent brute-force reference for $name..."
  ./bin/landscape-reference \
    --points "$BUILD_DIR/points-$name.tsv" \
    --queries "$BUILD_DIR/queries-$name.tsv" \
    --output "$BUILD_DIR/reference-$name.tsv"

  echo "[4/6] Running candidate kernel and locating first divergence for $name..."
  ./bin/landscape-query \
    --points "$BUILD_DIR/points-$name.tsv" \
    --queries "$BUILD_DIR/queries-$name.tsv" \
    --output "$BUILD_DIR/kernel-$name.tsv" \
    --stats "$BUILD_DIR/query-stats-$name.json"

  ./bin/landscape-verify compare \
    --queries "$BUILD_DIR/queries-$name.tsv" \
    --reference "$BUILD_DIR/reference-$name.tsv" \
    --candidate "$BUILD_DIR/kernel-$name.tsv" \
    --report "$BUILD_DIR/diff-$name.json"

  echo "[5/6] Running ten-round near-duplicate stability for $name..."
  ./bin/landscape-verify stability \
    --points "$BUILD_DIR/points-$name.tsv" \
    --queries "$BUILD_DIR/queries-$name.tsv" \
    --rounds 10 \
    --report "$BUILD_DIR/stability-$name.json"

  echo "[6/6] Benchmarking $name (combo tables + 50k tail sequence)..."
  ./bin/landscape-bench measure \
    --scale "$name" \
    --points "$BUILD_DIR/points-$name.tsv" \
    --queries "$BUILD_DIR/queries-$name.tsv" \
    --latency-queries "$BUILD_DIR/latency-$name.tsv" \
    --summary "$BUILD_DIR/bench-$name.summary.tsv" \
    --latency-detail "$BUILD_DIR/latency-detail-$name.tsv" \
    --block-detail "$BUILD_DIR/tail-blocks-$name.tsv" \
    --combo-calls 2000 \
    --combo-warmup 200 \
    --latency-warmup 1000 \
    --direct-calls 2000
done

cp "$BUILD_DIR/latency-detail-xlarge.tsv" "$RECORD_DIR/latency-detail-xlarge-50k.tsv"
cp "$BUILD_DIR/tail-blocks-xlarge.tsv" "$RECORD_DIR/tail-blocks-xlarge.tsv"

RAW_RECORD_DIR="$RECORD_DIR/raw"
mkdir -p "$RAW_RECORD_DIR"
cp "$BUILD_DIR"/bench-*.summary.tsv "$RAW_RECORD_DIR"/
cp "$BUILD_DIR"/diff-*.json "$RAW_RECORD_DIR"/
cp "$BUILD_DIR"/stability-*.json "$RAW_RECORD_DIR"/
cp "$BUILD_DIR"/manifest-*.json "$RAW_RECORD_DIR"/
cp "$BUILD_DIR"/query-stats-*.json "$RAW_RECORD_DIR"/
cp "$BUILD_DIR"/tail-blocks-*.tsv "$RAW_RECORD_DIR"/

./bin/landscape-report \
  --raw-dir "$BUILD_DIR" \
  --out "$RECORD_DIR/benchmark_record.json" \
  --markdown "$RECORD_DIR/benchmark_report.md"

echo "Acceptance artifacts:"
echo "  $RECORD_DIR/benchmark_record.json"
echo "  $RECORD_DIR/benchmark_report.md"
echo "  $BUILD_DIR/diff-*.json"
