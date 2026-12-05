#!/usr/bin/env bash
# 准备 Python 3.10 运行环境并安装 NumPy（可反复执行，幂等）
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.10 .venv
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
  fi
else
  .venv/bin/python -c "import numpy" 2>/dev/null || {
    if command -v uv >/dev/null 2>&1; then
      uv pip install --python .venv/bin/python -r requirements.txt
    else
      .venv/bin/python -m pip install -r requirements.txt
    fi
  }
fi

.venv/bin/python --version
.venv/bin/python -c "import numpy as np; print('numpy', np.__version__)"
echo "环境准备完成：./run.sh all"
