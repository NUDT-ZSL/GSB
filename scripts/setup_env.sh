#!/usr/bin/env bash
# 准备 Python 3 运行环境并安装 NumPy / SciPy（sqlite3 为标准库）。
# 在 WSL Ubuntu / Linux 上本机离线或联网均可执行；已具备依赖时可跳过。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
echo "[setup] 使用解释器: $($PYTHON_BIN --version)"

if [ ! -d ".venv" ]; then
  echo "[setup] 创建虚拟环境 .venv"
  "$PYTHON_BIN" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python - <<'PY'
import numpy, scipy, sqlite3
print(f"[setup] numpy {numpy.__version__}, scipy {scipy.__version__}, sqlite3 {sqlite3.sqlite_version}")
PY
echo "[setup] 完成。运行: source .venv/bin/activate && dairy-lab verify"
