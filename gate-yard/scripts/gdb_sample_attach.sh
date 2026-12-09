#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PID="${1:?usage: gdb_sample_attach.sh PID OUT_DIR [COUNT] [INTERVAL_SECONDS]}"
OUT="${2:?missing OUT_DIR}"
COUNT="${3:-6}"
INTERVAL="${4:-5}"
mkdir -p "$OUT"

GDB_BIN="${GDB_BIN:-$(command -v gdb || true)}"
if [[ -z "$GDB_BIN" && -x /tmp/tools-test/root/usr/bin/gdb ]]; then
    GDB_BIN=/tmp/tools-test/root/usr/bin/gdb
fi
if [[ -z "$GDB_BIN" ]]; then
    echo "gdb not found. Install with: sudo apt-get install -y gdb" >&2
    exit 1
fi
if [[ -d /tmp/tools-test/root/usr/lib/x86_64-linux-gnu ]]; then
    export LD_LIBRARY_PATH="/tmp/tools-test/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

for index in $(seq 1 "$COUNT"); do
    timestamp="$(date +%Y%m%dT%H%M%S)"
    output="$OUT/gdb-threads-${index}-${timestamp}.txt"
    echo "sample $index/$COUNT pid=$PID -> $output"
    "$GDB_BIN" -q -p "$PID" -batch -x "$ROOT/scripts/gdb-backtrace.gdb" \
        >"$output" 2>&1 || true
    if [[ "$index" -lt "$COUNT" ]]; then
        sleep "$INTERVAL"
    fi
done

grep -RInE 'pthread_mutex_lock|sem_wait|gate_business_run_schedule|process_one_request|__lll_lock_wait|futex' "$OUT" | head -200 > "$OUT/gdb-path-index.txt" || true
echo "GDB samples complete: $OUT"
