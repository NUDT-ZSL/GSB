#!/usr/bin/env bash
# 一键执行四个阶段：./run.sh [run.py 参数]，例如 ./run.sh all --seed 20240715
set -euo pipefail
cd "$(dirname "$0")"
exec python3 run.py "$@"
