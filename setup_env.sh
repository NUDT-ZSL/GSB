#!/usr/bin/env bash
# 一键准备 Python 3.10 运行环境并安装 NumPy（Linux / WSL Ubuntu）。
set -euo pipefail
cd "$(dirname "$0")"

if [ -x ".venv/bin/python" ] && .venv/bin/python -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 10) else 1)" 2>/dev/null; then
  echo "[setup] 已存在 Python 3.10 虚拟环境 .venv，仅同步依赖"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    .venv/bin/python -m pip install -r requirements.txt
  fi
elif command -v uv >/dev/null 2>&1; then
  echo "[setup] 使用 uv 创建 Python 3.10 虚拟环境 .venv"
  uv venv --python 3.10 .venv
  uv pip install --python .venv/bin/python -r requirements.txt
else
  if ! command -v python3.10 >/dev/null 2>&1; then
    echo "[setup] 未找到 python3.10。Ubuntu/WSL 可执行：" >&2
    echo "  sudo apt-get update && sudo apt-get install -y python3.10 python3.10-venv" >&2
    exit 1
  fi
  echo "[setup] 使用 python3.10 -m venv 创建 .venv"
  python3.10 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi

.venv/bin/python --version
.venv/bin/python -c "import numpy; print('numpy', numpy.__version__)"
echo "[setup] 完成。运行：.venv/bin/python run.py demo"
