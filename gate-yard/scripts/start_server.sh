#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

NAME="canonical"
HOST="127.0.0.1"
PORT="18080"
WORKERS="64"
QUERY_US="120"
LONG_MS="100"
LONG_CONCURRENCY="1"
SLOW_LOG_MS="100"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --name) NAME="$2"; shift 2 ;;
        --host) HOST="$2"; shift 2 ;;
        --port) PORT="$2"; shift 2 ;;
        --workers) WORKERS="$2"; shift 2 ;;
        --query-us) QUERY_US="$2"; shift 2 ;;
        --long-ms) LONG_MS="$2"; shift 2 ;;
        --long-concurrency) LONG_CONCURRENCY="$2"; shift 2 ;;
        --slow-log-ms) SLOW_LOG_MS="$2"; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [--name NAME] [--host HOST] [--port PORT] [--workers N] [--query-us US] [--long-ms MS] [--long-concurrency N]"
            exit 0
            ;;
        *) echo "Unknown argument: $1" >&2; exit 2 ;;
    esac
done

RUN_DIR="$ROOT/run"
LOG_DIR="$ROOT/logs"
mkdir -p "$RUN_DIR" "$LOG_DIR"
PIDFILE="$RUN_DIR/${NAME}.pid"
CONTROL_SOCKET="$RUN_DIR/${NAME}-control.sock"
LOG_FILE="$LOG_DIR/${NAME}-server.log"
STDOUT_LOG="$LOG_DIR/${NAME}-stdout.log"

if [[ -f "$PIDFILE" ]]; then
    OLD_PID="$(cat "$PIDFILE")"
    if kill -0 "$OLD_PID" 2>/dev/null; then
        echo "server $NAME already running pid=$OLD_PID port=$PORT"
        exit 0
    fi
fi

nohup setsid "$ROOT/bin/gate-server" \
    --host "$HOST" --port "$PORT" --workers "$WORKERS" \
    --query-us "$QUERY_US" --long-ms "$LONG_MS" \
    --long-concurrency "$LONG_CONCURRENCY" --slow-log-ms "$SLOW_LOG_MS" \
    --control-socket "$CONTROL_SOCKET" --log-file "$LOG_FILE" \
    >"$STDOUT_LOG" 2>&1 &
SERVER_PID=$!
echo "$SERVER_PID" > "$PIDFILE"

for _ in $(seq 1 80); do
    if python3 "$ROOT/scripts/gatectl.py" "$CONTROL_SOCKET" PING 2>/dev/null | grep -q '^PONG'; then
        echo "started $NAME pid=$SERVER_PID host=$HOST port=$PORT socket=$CONTROL_SOCKET log=$LOG_FILE"
        exit 0
    fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
        echo "server $NAME exited during startup" >&2
        tail -80 "$LOG_FILE" >&2 || true
        tail -80 "$STDOUT_LOG" >&2 || true
        exit 1
    fi
    sleep 0.1
done

echo "timed out waiting for control socket $CONTROL_SOCKET" >&2
exit 1
