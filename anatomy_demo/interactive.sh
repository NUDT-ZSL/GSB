#!/usr/bin/env bash
# 启动本机交互入口：逐行键入操作，help 查看语法，Ctrl-D 结束。
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON:-python3}"
[ -f data/anatomy_hierarchy.json ] || "$PYTHON_BIN" -m anatomy_kernel.generate --out data
exec "$PYTHON_BIN" -m anatomy_kernel.cli \
  --hierarchy data/anatomy_hierarchy.json \
  --report work/report.json \
  --markdown work/report.md \
  --snapshot-dir work/snapshots
