#!/usr/bin/env bash
# 运行人工边界样本 + 局部/全量比对 + 回退回放 + CLI 端到端校验。
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON:-python3}"
"$PYTHON_BIN" -m anatomy_kernel.validate
