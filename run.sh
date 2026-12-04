#!/usr/bin/env bash
# 珠宝缺陷候选复检与偏好配对组件入口。
# 用法: ./run.sh [generate|run|repro|fixture] [--config config/jewelry_review.json] [--strict]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON:-python3}"

if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
  echo "[run.sh] 未检测到 NumPy，先执行 bash setup.sh 安装依赖。" >&2
  exit 3
fi

exec "$PYTHON_BIN" -m jewelry_review "$@"
