#!/usr/bin/env bash
# 运行独立验收（真值核对、独立加权复算、排序/约束校验、快照版本、诊断退出码）。
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
exec "$PYTHON" tests/acceptance_check.py "$@"
