#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON:-python3}"
ROOT="${ROOT:-artifacts/parcel-shard-kernel}"
BASE_SAMPLES="${BASE_SAMPLES:-256}"
SCALE_FACTOR="${SCALE_FACTOR:-4}"
PRODUCTION_SHARDS="${PRODUCTION_SHARDS:-8}"
PERFORMANCE_REPEATS="${PERFORMANCE_REPEATS:-5}"
REFERENCE_THREADS="${REFERENCE_THREADS:-1}"

"$PYTHON_BIN" -m parcel_shard_kernel.cli acceptance \
  --root "$ROOT" \
  --base-samples "$BASE_SAMPLES" \
  --scale-factor "$SCALE_FACTOR" \
  --production-shards "$PRODUCTION_SHARDS" \
  --performance-repeats "$PERFORMANCE_REPEATS" \
  --reference-threads "$REFERENCE_THREADS" \
  --require-go-live
