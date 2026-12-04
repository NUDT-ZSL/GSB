#!/usr/bin/env bash
# 准备 Python 3 运行环境并安装 NumPy / Pillow 到工作目录 .pylibs（无需 root/venv）。
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
echo "[setup] 使用解释器: $($PY --version 2>&1)"

if [ ! -d .pylibs/numpy ] || [ ! -d .pylibs/PIL ]; then
  echo "[setup] 安装依赖到 .pylibs ..."
  "$PY" -m pip install --upgrade pip
  "$PY" -m pip install --target=.pylibs -r requirements.txt
fi

PYTHONPATH="$PWD/.pylibs${PYTHONPATH:+:$PYTHONPATH}" "$PY" - <<'PY'
import numpy, PIL
print(f"[setup] 依赖就绪: numpy {numpy.__version__}, Pillow {PIL.__version__}")
PY
echo "[setup] 完成。后续请使用 ./run.sh <command>（自动加载 .pylibs）。"
