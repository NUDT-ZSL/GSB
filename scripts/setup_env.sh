#!/usr/bin/env bash
# 准备 Python 运行环境并安装 NumPy（WSL Ubuntu Linux）。
# 若系统/当前 Python 已可导入 NumPy，则直接复用；否则在仓库内创建 .venv 并安装依赖。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
echo "[setup] 使用解释器: $($PYTHON_BIN --version 2>&1)"

if "$PYTHON_BIN" -c "import numpy" 2>/dev/null; then
  echo "[setup] 当前 Python 已安装 NumPy: $($PYTHON_BIN -c 'import numpy; print(numpy.__version__)')"
  exit 0
fi

echo "[setup] 当前 Python 缺少 NumPy，创建 .venv ..."
"$PYTHON_BIN" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
echo "[setup] 完成。后续请执行: source .venv/bin/activate"
python -c "import numpy; print('[setup] numpy', numpy.__version__)"
