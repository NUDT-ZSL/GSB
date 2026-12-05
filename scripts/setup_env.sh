#!/usr/bin/env bash
# 在 WSL Ubuntu 上准备 Python 环境并安装 NumPy / Flask。
# 优先复用本机已有 Python（评测环境中 numpy/flask 已随 python-base 提供）；
# 需要独立虚拟环境时设置 USE_VENV=1 后运行本脚本。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
echo "[setup] 使用解释器: $($PYTHON_BIN -c 'import sys; print(sys.executable)')"

if [[ "${USE_VENV:-0}" == "1" ]]; then
  VENV_DIR="${VENV_DIR:-.venv}"
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    echo "[setup] 创建虚拟环境 $VENV_DIR"
    "$PYTHON_BIN" -m venv "$VENV_DIR"
  fi
  # shellcheck disable=SC1090
  source "$VENV_DIR/bin/activate"
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
else
  if ! "$PYTHON_BIN" -c "import numpy, flask" 2>/dev/null; then
    echo "[setup] 缺少 numpy/flask，开始安装 ..."
    "$PYTHON_BIN" -m pip install -r requirements.txt
  fi
fi

"$PYTHON_BIN" -c "import numpy, flask; print('[setup] numpy', numpy.__version__, '| flask', flask.__version__)"
echo "[setup] 完成。运行: python -m dance_workbench.cli all"
