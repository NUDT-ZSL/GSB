#!/usr/bin/env bash
# 夜间批量训练前的分片预取流水线一键入口（WSL Ubuntu / Python 3 标准库）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON:-python3}"
exec "$PYTHON_BIN" main.py "$@"
