#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> TypeScript typecheck"
npm run typecheck

echo "==> Node test suite"
npm test

echo "==> Build TypeScript"
npm run build

echo "==> Generate deterministic 400/1200 corpus and independent references"
npm run generate

echo "==> Build public page and Chromium lab state"
npm run build-view

echo "==> 400-fragment repeated-batch benchmark"
node --expose-gc dist/src/cli/benchmark.js --scale=1 --iterations=101 --out=artifacts/perf-400.json

echo "==> 1200-fragment repeated-batch benchmark"
node --expose-gc dist/src/cli/benchmark.js --scale=3 --iterations=101 --out=artifacts/perf-1200.json

echo "==> Independent fresh-process performance/memory ratio sampling"
PERF_SAMPLES="${PERF_SAMPLES:-11}"
if command -v taskset >/dev/null 2>&1 && [ -n "${PERF_PIN_CPU:-20}" ]; then
  PERF_SAMPLES="$PERF_SAMPLES" taskset -c "${PERF_PIN_CPU:-20}" node scripts/measure-performance.mjs
else
  PERF_SAMPLES="$PERF_SAMPLES" node scripts/measure-performance.mjs
fi

echo "==> Chromium attribution, public merge, evidence and final gates"
npx tsx src/cli/acceptance.ts

echo "ACCEPTANCE SCRIPT COMPLETED"
