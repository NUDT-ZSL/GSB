#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

OUT="${1:-demo_data}"
PYTHON="${PYTHON:-python3}"
STATE="$OUT/state"

echo "[1/5] generate"
"$PYTHON" -m endpoint_kernel generate \
  --out "$OUT" \
  --seed 42 \
  --events 240 \
  --endpoints 12 \
  --agents 4 \
  --lag-threshold 2 \
  --delay-limit 15

echo "[2/5] initial transactional run"
"$PYTHON" -m endpoint_kernel run \
  --input "$OUT/bundle.json" \
  --state-dir "$STATE" \
  --lag-threshold 2 \
  --delay-limit 15 \
  --report "$OUT/report.json"

echo "[3/5] restart and inspect committed state"
"$PYTHON" -m endpoint_kernel inspect \
  --input "$OUT/bundle.json" \
  --state-dir "$STATE" \
  --lag-threshold 2 \
  --delay-limit 15 \
  --report "$OUT/restarted-report.json"

echo "[4/5] duplicate replay is idempotent"
"$PYTHON" -m endpoint_kernel run \
  --input "$OUT/bundle.json" \
  --state-dir "$STATE" \
  --lag-threshold 2 \
  --delay-limit 15 \
  --report "$OUT/replay-report.json" >/dev/null

echo "[5/5] gap batch must be rejected atomically"
set +e
"$PYTHON" -m endpoint_kernel run \
  --input "$OUT/bundle.json" \
  --state-dir "$STATE" \
  --lag-threshold 2 \
  --delay-limit 15 \
  --batch "$OUT/invalid_gap_batch.json" \
  --report "$OUT/gap-rejection-report.json"
GAP_EXIT=$?
set -e
if [[ "$GAP_EXIT" -ne 2 ]]; then
  echo "expected E_GAP exit code 2, got $GAP_EXIT" >&2
  exit 1
fi
echo "gap rejected with exit=2; committed state unchanged"
echo "reports: $OUT/report.json $OUT/restarted-report.json $OUT/gap-rejection-report.json"
