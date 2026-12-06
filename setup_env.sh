#!/usr/bin/env bash
# 准备 Linux(WSL Ubuntu) Python3 运行环境并安装运行所需的 NumPy。
# 内核与生成器仅依赖 NumPy + Python 标准库，全程不访问外部服务。
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
echo "[setup] 使用 Python: $($PY --version 2>&1) @ $(command -v "$PY")"

if "$PY" -c "import sys; assert sys.version_info >= (3, 9), 'need Python 3.9+'"; then
  echo "[setup] Python 版本满足要求"
fi

if "$PY" -c "import numpy; print('[setup] 已安装 NumPy', numpy.__version__)" 2>/dev/null; then
  echo "[setup] 跳过安装"
else
  echo "[setup] 未检测到 NumPy，开始安装 requirements.txt ..."
  "$PY" -m pip install --upgrade pip
  "$PY" -m pip install -r requirements.txt
fi

"$PY" -c "import numpy; print('[setup] OK: numpy', numpy.__version__, numpy.__file__)"
echo "[setup] 环境准备完成。可运行: python3 run_pipeline.py"
