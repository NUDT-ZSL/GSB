#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
REPEATS="${REPEATS:-11}"
PERF_REPEATS="${PERF_REPEATS:-7}"
OUT="${OUT:-artifacts/haptic-acceptance}"

"$PYTHON_BIN" -m haptic_train.acceptance \
  --data-root data \
  --out "$OUT" \
  --repeats "$REPEATS" \
  --perf-repeats "$PERF_REPEATS" \
  "$@"
