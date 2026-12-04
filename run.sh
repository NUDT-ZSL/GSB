#!/usr/bin/env bash
# 织物条纹检测链路统一入口
set -euo pipefail
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python fabric_cli.py "$@"
else
  exec python3 fabric_cli.py "$@"
fi
