#!/usr/bin/env bash
# 准备 Python 3 运行环境并安装 NumPy（无需外部服务；优先使用当前解释器）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "[setup] 未找到 python3，请先安装 Python 3.10+。" >&2
  exit 1
fi

"$PYTHON_BIN" --version

if "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
  "$PYTHON_BIN" -c "import numpy; print('[setup] NumPy 已可用:', numpy.__version__)"
else
  echo "[setup] 安装 NumPy ..."
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi

chmod +x run.sh 2>/dev/null || true
echo "[setup] 完成。运行 ./run.sh run 即可执行完整流程。"
