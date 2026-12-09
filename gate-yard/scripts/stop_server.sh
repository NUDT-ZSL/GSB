#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="canonical"
FORCE=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --name) NAME="$2"; shift 2 ;;
        --force) FORCE=1; shift ;;
        -h|--help) echo "Usage: $0 [--name NAME] [--force]"; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; exit 2 ;;
    esac
done

PIDFILE="$ROOT/run/${NAME}.pid"
SOCKET="$ROOT/run/${NAME}-control.sock"
if [[ ! -f "$PIDFILE" ]]; then
    echo "no pid file for $NAME"
    exit 0
fi

PID="$(cat "$PIDFILE")"
if kill -0 "$PID" 2>/dev/null; then
    kill -TERM "$PID" 2>/dev/null || true
    for _ in $(seq 1 100); do
        if ! kill -0 "$PID" 2>/dev/null; then
            break
        fi
        sleep 0.1
    done
    if kill -0 "$PID" 2>/dev/null; then
        if [[ "$FORCE" -eq 1 ]]; then
            kill -KILL "$PID" 2>/dev/null || true
        else
            echo "server $NAME pid=$PID still running after SIGTERM" >&2
            exit 1
        fi
    fi
    echo "stopped $NAME pid=$PID"
else
    echo "server $NAME pid=$PID not running"
fi
rm -f "$PIDFILE" "$SOCKET"
