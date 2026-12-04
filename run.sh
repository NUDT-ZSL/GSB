#!/usr/bin/env bash
# 冰川边界候选融合裁决算子入口包装：等价于 python3 run.py "$@"
set -euo pipefail
cd "$(dirname "$0")"
exec python3 run.py "$@"
