#!/usr/bin/env bash
# 准备 Python 运行环境并安装 NumPy（指标计算与自助重采样）。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
echo "[setup] 使用解释器: $($PYTHON --version 2>&1) @ $(command -v "$PYTHON")"

if ! "$PYTHON" -c "import numpy" >/dev/null 2>&1; then
  echo "[setup] 未检测到 NumPy，执行 pip install -r requirements.txt ..."
  "$PYTHON" -m pip install -r requirements.txt
else
  "$PYTHON" -c "import numpy; print('[setup] NumPy 已就绪:', numpy.__version__)"
fi

# 可选：以可编辑方式安装本包，使 `recwb` 命令与 `python -m recwb.cli` 全局可用。
if "$PYTHON" -m pip install -e . --no-deps >/dev/null 2>&1; then
  echo "[setup] recwb 已可编辑安装"
else
  echo "[setup] 可编辑安装跳过；运行时请使用 PYTHONPATH=src 或根目录 ./run.py"
fi

echo "[setup] 环境准备完成"
