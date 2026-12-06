#!/usr/bin/env bash
# 准备 Python 3 运行环境并安装 NumPy。
# 用法: bash setup_env.sh [python解释器路径]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_BIN="${1:-${PYTHON:-python3}}"
VENV_DIR="$ROOT/.venv"

echo "[setup] 使用解释器: $PY_BIN"
"$PY_BIN" --version

if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "[setup] 创建虚拟环境 $VENV_DIR"
  if "$PY_BIN" -m venv "$VENV_DIR" 2>/dev/null; then
    "$VENV_DIR/bin/python" -m pip install --upgrade pip || true
    "$VENV_DIR/bin/python" -m pip install -r "$ROOT/requirements.txt"
  else
    echo "[setup] 当前解释器缺少 venv/ensurepip（如 Ubuntu 可安装 python3-venv）。"
    echo "[setup] 回退为直接在当前解释器中安装 NumPy。"
    "$PY_BIN" -m pip install -r "$ROOT/requirements.txt" || "$PY_BIN" -m pip install --user numpy
  fi
fi

if [ -x "$VENV_DIR/bin/python" ] && "$VENV_DIR/bin/python" -c 'import numpy' 2>/dev/null; then
  "$VENV_DIR/bin/python" -c 'import sys, numpy; print("[setup] OK:", sys.version.split()[0], "numpy", numpy.__version__)'
else
  "$PY_BIN" -c 'import sys, numpy; print("[setup] OK (system):", sys.version.split()[0], "numpy", numpy.__version__)'
fi
