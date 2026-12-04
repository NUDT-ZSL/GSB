#!/usr/bin/env bash
# 启动资源版本存储服务（默认 127.0.0.1:8765，数据目录 ./data）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

PYTHON="${PYTHON:-python3}"
exec "${PYTHON}" app.py "$@"
