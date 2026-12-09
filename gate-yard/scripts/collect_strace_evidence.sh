#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/evidence/diagnostic/strace-c64-r10}"
PORT="${2:-18085}"
CONNECTIONS="${3:-64}"
RATIO_BP="${4:-1000}"
mkdir -p "$OUT" "$ROOT/run"

STRACE_BIN="${GATE_STRACE:-$(command -v strace || true)}"
if [[ -z "$STRACE_BIN" && -x /tmp/tools-test/root/usr/bin/strace ]]; then
    STRACE_BIN=/tmp/tools-test/root/usr/bin/strace
fi
if [[ -z "$STRACE_BIN" ]]; then
    echo "strace not found. Install with: sudo apt-get install -y strace" >&2
    exit 1
fi
if [[ -d /tmp/tools-test/root/usr/lib/x86_64-linux-gnu ]]; then
    export LD_LIBRARY_PATH="/tmp/tools-test/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

CONTROL_SOCKET="$ROOT/run/diagnostic-control.sock"
PIDFILE="$ROOT/run/diagnostic.pid"
STRACE_LOG="$OUT/strace-futex-stack.log"

"$ROOT/scripts/stop_server.sh" --name diagnostic >/dev/null 2>&1 || true

"$STRACE_BIN" -f -k -tt -T \
    --stack-trace-frame-limit=24 \
    -e trace=futex \
    -o "$STRACE_LOG" \
    "$ROOT/bin/gate-server" \
    --host 127.0.0.1 --port "$PORT" --workers 64 \
    --query-us 120 --long-ms 100 --long-concurrency 1 \
    --slow-log-ms 20 \
    --control-socket "$CONTROL_SOCKET" \
    --log-file "$OUT/diagnostic-server.log" \
    >"$OUT/strace-stdout.log" 2>&1 &
STRACE_PID=$!
echo "$STRACE_PID" > "$OUT/strace.pid"

for _ in $(seq 1 80); do
    if python3 "$ROOT/scripts/gatectl.py" "$CONTROL_SOCKET" PING 2>/dev/null | grep -q '^PONG'; then
        break
    fi
    sleep 0.1
done

STATUS="$(python3 "$ROOT/scripts/gatectl.py" "$CONTROL_SOCKET" STATUS)"
SERVER_PID="$(sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' <<<"$STATUS" | head -1)"
echo "$SERVER_PID" > "$PIDFILE"
echo "strace_pid=$STRACE_PID server_pid=$SERVER_PID out=$OUT"

python3 "$ROOT/scripts/run_repair_campaign.py" \
    --name diagnostic-c64-r10 \
    --out-dir "$OUT/campaign" \
    --port "$PORT" \
    --control-socket "$CONTROL_SOCKET" \
    --server-pid "$SERVER_PID" \
    --connections "$CONNECTIONS" \
    --duration 70 \
    --repair-at-seconds 20 \
    --post-repair-warmup-seconds 5 \
    --post-repair-window-seconds 40 \
    --seed 20261209 \
    --ratio-bp "$RATIO_BP"

python3 "$ROOT/scripts/parse_strace.py" \
    --log "$STRACE_LOG" \
    --output-json "$OUT/strace-attribution.json" \
    --output-text "$OUT/strace-attribution.txt" \
    --long-threshold-ms 20 \
    --top 50

python3 "$ROOT/scripts/extract_strace_business.py" \
    --log "$STRACE_LOG" \
    --server-log "$OUT/diagnostic-server.log" \
    --output-json "$OUT/strace-business-attribution.json" \
    --output-text "$OUT/strace-business-attribution.txt" || true

"$ROOT/scripts/stop_server.sh" --name diagnostic >/dev/null 2>&1 || true
if kill -0 "$SERVER_PID" 2>/dev/null; then
    kill -TERM "$SERVER_PID" "$STRACE_PID" 2>/dev/null || true
    sleep 2
fi
if kill -0 "$SERVER_PID" 2>/dev/null; then
    kill -KILL "$SERVER_PID" 2>/dev/null || true
fi
if kill -0 "$STRACE_PID" 2>/dev/null; then
    kill -KILL "$STRACE_PID" 2>/dev/null || true
fi
wait "$STRACE_PID" 2>/dev/null || true
echo "strace evidence complete: $OUT"
