#!/usr/bin/env bash
# 准备 Linux (WSL Ubuntu) 上的 Python 3 运行环境，并确保安装 NumPy 与 Pillow。
# 优先复用当前已可用的 python3；若项目内存在 .venv 则优先使用它。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PY="$ROOT/.venv/bin/python"
  echo "[setup] 使用项目虚拟环境: $PY"
else
  PY="${PYTHON:-python3}"
  echo "[setup] 使用解释器: $PY ($($PY --version 2>&1))"
  if ! "$PY" -c "import numpy, PIL" >/dev/null 2>&1; then
    echo "[setup] 未检测到 NumPy/Pillow，尝试创建 .venv 并安装依赖..."
    "$PY" -m venv --system-site-packages .venv
    PY="$ROOT/.venv/bin/python"
    "$PY" -m pip install --upgrade pip
    "$PY" -m pip install -r requirements.txt
  else
    echo "[setup] NumPy/Pillow 已可用:"
    "$PY" -c "import numpy, PIL; print('  numpy', numpy.__version__, '| Pillow', PIL.__version__)"
  fi
fi

"$PY" -c "import numpy, PIL; print('[setup] 依赖检查通过: numpy', numpy.__version__, '| Pillow', PIL.__version__)"
echo "[setup] 完成。运行 ./run_demo.sh 执行完整演示与验收。"
