#!/usr/bin/env bash
# 准备 Python 运行环境并安装 NumPy / scikit-learn / Flask。
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "[setup] Python: $("$PYTHON_BIN" --version 2>&1) ($(command -v "$PYTHON_BIN"))"

USE_PY="$PYTHON_BIN"
if [ ! -d ".venv" ]; then
  echo "[setup] 尝试创建隔离虚拟环境 .venv ..."
  if "$PYTHON_BIN" -m venv .venv --system-site-packages >/tmp/spectral_venv_setup.log 2>&1 \
     && .venv/bin/python -m pip --version >/dev/null 2>&1; then
    echo "[setup] 已创建 .venv（--system-site-packages），后续使用 .venv/bin/python"
    USE_PY="$PROJECT_DIR/.venv/bin/python"
    "$USE_PY" -m pip install --upgrade pip
  else
    echo "[setup] 当前 Python 缺少 ensurepip（详见 /tmp/spectral_venv_setup.log），"
    echo "[setup] 改为直接在当前解释器安装依赖（NumPy / scikit-learn / Flask / pytest）。"
    rm -rf .venv
  fi
fi

"$USE_PY" -m pip install -r requirements.txt
"$USE_PY" -c "import numpy, sklearn, flask, pytest; print('[setup] numpy', numpy.__version__, '| scikit-learn', sklearn.__version__, '| flask', flask.__version__, '| pytest', pytest.__version__)"
echo "[setup] 完成。运行：$USE_PY run.py （或先 bash scripts/run_all.sh）"
