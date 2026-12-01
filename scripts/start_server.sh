#!/usr/bin/env bash
# 启动本地体检服务（仅监听回环 127.0.0.1:8765）。
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8765}"
PYTHON_BIN="${PYTHON:-python3}"
REQUESTED_PORT="$PORT"
if ! "$PYTHON_BIN" -c "import socket; s=socket.socket(); s.bind(('127.0.0.1', int('$PORT'))); s.close()" 2>/dev/null; then
  PORT="$("$PYTHON_BIN" -c "import socket; s=socket.socket(); s.bind(('127.0.0.1', 0)); print(s.getsockname()[1]); s.close()")"
  echo "端口 $REQUESTED_PORT 不可用，自动改用空闲端口 $PORT" >&2
fi
exec "$PYTHON_BIN" -m claim_pipeline.server --host 127.0.0.1 --port "$PORT"
