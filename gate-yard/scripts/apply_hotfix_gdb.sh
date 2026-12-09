#!/usr/bin/env bash
set -euo pipefail
PID="${1:?usage: apply_hotfix_gdb.sh PID}"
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

"$GDB_BIN" -q -p "$PID" -batch \
    -ex 'set pagination off' \
    -ex 'set confirm off' \
    -ex 'call (int)apply_online_fix()' \
    -ex 'detach' \
    -ex 'quit'

echo "GDB hotfix call completed for pid=$PID"
