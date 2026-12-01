#!/usr/bin/env bash
# 准备本地 Python 运行环境并安装 NumPy（可选：创建项目内 .venv）。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON:-python3}"
echo "使用解释器: $($PYTHON_BIN --version 2>&1) @ $(command -v "$PYTHON_BIN")"

if [ "${CREATE_VENV:-0}" = "1" ]; then
  echo "创建虚拟环境 .venv ..."
  "$PYTHON_BIN" -m venv .venv
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
  python -c "import numpy; print('numpy', numpy.__version__)"
else
  if ! "$PYTHON_BIN" -c "import numpy" 2>/dev/null; then
    echo "未检测到 NumPy，开始安装 requirements.txt ..."
    "$PYTHON_BIN" -m pip install -r requirements.txt
  fi
  "$PYTHON_BIN" -c "import numpy; print('numpy ready:', numpy.__version__)"
fi
echo "环境准备完成。"
