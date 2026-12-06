#!/usr/bin/env bash
# 在 WSL Ubuntu 上准备 Python 3 运行环境并安装 NumPy / Pillow。
# 用法: bash setup_env.sh
# 说明: 组件运行期完全离线；本脚本仅在准备环境时需要访问 PyPI（或使用已装依赖）。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
CHOSEN_PY=""

echo "[1/4] 检查 Python 3 ..."
"$PYTHON_BIN" --version

echo "[2/4] 创建项目虚拟环境 .venv ..."
if "$PYTHON_BIN" -m venv .venv 2>/tmp/pc_venv_create.log && .venv/bin/python -m pip --version >/dev/null 2>&1; then
  # 标准路径：venv 自带 pip
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install --upgrade pip
  pip install -r requirements.txt
  CHOSEN_PY="python"
else
  echo "  标准 venv/pip 不可用（Debian/Ubuntu 需 python3-venv / ensurepip）。"
  echo "  尝试 --without-pip + get-pip 引导 ..."
  rm -rf .venv
  if "$PYTHON_BIN" -m venv --without-pip .venv \
      && { command -v curl >/dev/null && curl -fsSL https://bootstrap.pypa.io/get-pip.py -o /tmp/pc_get_pip.py \
           || "$PYTHON_BIN" -c "import urllib.request; urllib.request.urlretrieve('https://bootstrap.pypa.io/get-pip.py','/tmp/pc_get_pip.py')"; } \
      && .venv/bin/python /tmp/pc_get_pip.py \
      && .venv/bin/python -m pip install -r requirements.txt; then
    CHOSEN_PY=".venv/bin/python"
  else
    echo "  虚拟环境引导失败，回退到当前解释器 $PYTHON_BIN 安装依赖 ..."
    rm -rf .venv
    "$PYTHON_BIN" -m pip install -r requirements.txt
    CHOSEN_PY="$PYTHON_BIN"
  fi
fi

echo "[3/4] 安装 NumPy 与 Pillow ..."
if [ "$CHOSEN_PY" != "python" ]; then
  "$CHOSEN_PY" -m pip install -r requirements.txt >/dev/null 2>&1 || true
fi
"$CHOSEN_PY" -c "import numpy, PIL; print('  NumPy', numpy.__version__, '| Pillow', PIL.__version__)"

echo "[4/4] 运行单元测试 ..."
 "$CHOSEN_PY" -m unittest discover -s tests -v

echo
echo "环境准备完成。运行示例:"
echo "  .venv/bin/python run_demo.py"
echo "  或激活环境后: python run_demo.py"
echo "  若使用回退解释器: $PYTHON_BIN run_demo.py"
