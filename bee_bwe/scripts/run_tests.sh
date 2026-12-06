#!/usr/bin/env bash
# 运行全部单元/集成测试。
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
"$PY" -m pytest tests/ -q
