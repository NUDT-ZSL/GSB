#!/usr/bin/env bash
# 一键运行：生成固定种子事件流 → 状态机/裁决 → SQLite → 独立审计 → 报告
set -euo pipefail
cd "$(dirname "$0")"
python3 run.py run "$@"
