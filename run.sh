#!/usr/bin/env bash
# 一键准备环境并运行重建内核主程序。
set -euo pipefail
cd "$(dirname "$0")"
bash setup_env.sh
exec python3 run.py "$@"
