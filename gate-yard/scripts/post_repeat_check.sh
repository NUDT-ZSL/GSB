#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="${NAME:-canonical}"
PORT="${PORT:-18080}"
DURATION="${DURATION:-120}"
CONNECTIONS="${CONNECTIONS:-32}"
RATIO_BP="${RATIO_BP:-500}"
SEED="${SEED:-20261209}"
OUT="${OUT:-$ROOT/evidence/final/repeat-default-c32-r05}"
REPAIR="${REPAIR:-1}"
mkdir -p "$OUT"

PIDFILE="$ROOT/run/${NAME}.pid"
SOCKET="$ROOT/run/${NAME}-control.sock"
PID="$(cat "$PIDFILE")"

if [[ "$REPAIR" == "1" ]]; then
    echo "Applying online repair to $NAME pid=$PID"
    python3 "$ROOT/scripts/gatectl.py" "$SOCKET" REPAIR | tee "$OUT/repair-repeat.txt"
fi

python3 "$ROOT/scripts/check_resources.py" \
    --pid "$PID" --duration "$((DURATION + 20))" --interval 1 \
    --output "$OUT/resource.json" >"$OUT/resource-check.log" 2>&1 &
RESOURCE_PID=$!

python3 "$ROOT/scripts/run_load.py" \
    --name "repeat-fixed-c${CONNECTIONS}-r${RATIO_BP}-d${DURATION}" \
    --out-dir "$OUT/load" \
    --port "$PORT" --connections "$CONNECTIONS" --duration "$DURATION" \
    --seed "$SEED" --ratio-bp "$RATIO_BP" --server-pid "$PID" \
    --window-last-seconds 100

wait "$RESOURCE_PID"

python3 "$ROOT/scripts/check_limits.py" \
    --metrics "$OUT/load/metrics.json" \
    --resource "$OUT/resource.json" \
    --output "$OUT/limits.json"

"$ROOT/bin/gate-client" --host 127.0.0.1 --port "$PORT" \
    --connections 4 --duration 5 --seed "$SEED" --long-ratio-bp "$RATIO_BP" \
    --csv "$OUT/post-smoke.csv" --summary "$OUT/post-smoke.json" \
    --label post-load-smoke | tee "$OUT/post-smoke.log"

python3 "$ROOT/scripts/gatectl.py" "$SOCKET" STATUS | tee "$OUT/server-status-after.txt"
echo "Post-repeat check complete: $OUT"
