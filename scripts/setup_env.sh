#!/usr/bin/env bash
# 准备离线运行环境：优先使用项目内 uv 虚拟环境并安装 NumPy；
# 若 uv/venv 不可用，则回退到当前 python3 并确保 numpy 可导入。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-python3}"

if command -v uv >/dev/null 2>&1; then
  echo "[setup] using uv to create ./venv"
  uv venv venv --python "$(command -v python3)"
  uv pip install --python venv/bin/python -r requirements.txt
  echo "[setup] done: venv/bin/python"
  exit 0
fi

if "$PY" -c "import numpy" >/dev/null 2>&1; then
  echo "[setup] $PY already has numpy"
else
  echo "[setup] installing numpy for $PY"
  "$PY" -m pip install -r requirements.txt
fi
echo "[setup] done: use $PY run_pipeline.py"
