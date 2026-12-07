#!/usr/bin/env bash
# 离线优先的 Python 环境准备：优先使用系统/共享 Python 中已有的 NumPy，
# 也可创建 .venv 并安装 requirements.txt（需要网络或本地 wheel 缓存）。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
echo "[setup] python: $($PYTHON --version)"

if "$PYTHON" -c "import numpy" 2>/dev/null; then
  echo "[setup] NumPy already available: $($PYTHON -c 'import numpy; print(numpy.__version__)')"
else
  echo "[setup] installing NumPy into user site..."
  "$PYTHON" -m pip install --user "numpy>=2.0"
fi

if [ "${CREATE_VENV:-0}" = "1" ]; then
  "$PYTHON" -m venv .venv
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install -r requirements.txt
fi

"$PYTHON" -c "import numpy; print('[setup] numpy', numpy.__version__)"
echo "[setup] done. Run: python3 run.py --help"
