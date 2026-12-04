#!/usr/bin/env bash
# 处理台统一入口：./run.sh generate|process|report|review|reviews|search|dashboard|show|verify|all
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
if [ -d .pylibs ]; then
  export PYTHONPATH="$PWD/.pylibs${PYTHONPATH:+:$PYTHONPATH}"
fi
exec "$PY" -m trail_archive.pipeline "$@"
