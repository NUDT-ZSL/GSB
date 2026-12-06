#!/usr/bin/env bash
# 准备 Python 运行环境并安装 NumPy（WSL Ubuntu / 通用 Linux）。
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
echo "[setup] using $($PYTHON --version) at $(command -v "$PYTHON")"

if [ "${CREATE_VENV:-0}" = "1" ]; then
  echo "[setup] creating .venv"
  "$PYTHON" -m venv .venv
  # shellcheck disable=SC1091
  source .venv/bin/activate
  PYTHON=python
fi

"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -r requirements.txt
"$PYTHON" - <<'PY'
import numpy, sqlite3, sys
print(f"[setup] numpy {numpy.__version__}, sqlite {sqlite3.sqlite_version}, python {sys.version.split()[0]}")
PY
echo "[setup] done. Run: python3 swim_search.py run"
