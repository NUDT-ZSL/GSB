#!/usr/bin/env bash
# 本地处理台环境准备：Python 3 + NumPy + Pillow
# 优先使用 uv 创建项目内 .venv；若无 uv 则回退到系统 Python。
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"

if command -v uv >/dev/null 2>&1; then
  echo "[setup] 使用 uv 创建虚拟环境 .venv"
  if [ ! -x .venv/bin/python ]; then
    uv venv .venv --python "$PYTHON_BIN" || uv venv .venv
  else
    echo "[setup] .venv 已存在，跳过创建"
  fi
  uv pip install --python .venv/bin/python -r requirements.txt
  .venv/bin/python -c "import numpy, PIL; print('[setup] numpy', numpy.__version__, '| Pillow', PIL.__version__)"
else
  echo "[setup] 未找到 uv，使用系统 Python: $($PYTHON_BIN --version 2>&1)"
  "$PYTHON_BIN" -m pip install -r requirements.txt || \
    "$PYTHON_BIN" -m pip install --user -r requirements.txt
  "$PYTHON_BIN" -c "import numpy, PIL; print('[setup] numpy', numpy.__version__, '| Pillow', PIL.__version__)"
fi

echo "[setup] 完成。运行: ./run.sh all"
