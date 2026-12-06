#!/usr/bin/env bash
# 本机可反复运行的入口：优先使用 Python 3.10 虚拟环境 .venv
set -euo pipefail
cd "$(dirname "$0")"
if [[ -x ".venv/bin/python" ]]; then
  PY=".venv/bin/python"
else
  PY="python3"
fi
exec "$PY" -m audio_lab "$@"
