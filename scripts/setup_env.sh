#!/usr/bin/env bash
# 准备 Linux（WSL Ubuntu）Python 运行环境：NumPy + SQLite（标准库）+ pytest。
# 已具备 numpy 的解释器会直接跳过虚拟环境创建；ensurepip 不可用时回退到当前解释器。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
echo "[setup] 仓库根目录: $ROOT"
echo "[setup] 使用解释器: $($PYTHON_BIN --version 2>&1) ($(command -v "$PYTHON_BIN"))"

if "$PYTHON_BIN" -c "import numpy, sqlite3" 2>/dev/null; then
  "$PYTHON_BIN" - <<'PY'
import numpy, sqlite3
print(f"[setup] 依赖已就绪: numpy {numpy.__version__}, sqlite3 {sqlite3.sqlite_version}")
PY
  echo "[setup] 无需创建虚拟环境。直接运行: python3 run.py verify"
  exit 0
fi

if [ ! -d ".venv" ]; then
  echo "[setup] 当前解释器缺少 numpy，尝试创建 .venv ..."
  if "$PYTHON_BIN" -m venv .venv 2>/tmp/gsb_venv_err.log; then
    echo "[setup] 虚拟环境创建成功"
  else
    echo "[setup] venv/ensurepip 不可用（可安装 python3-venv），回退到当前解释器 pip 安装"
    cat /tmp/gsb_venv_err.log | tail -3 || true
    "$PYTHON_BIN" -m pip install --upgrade pip || true
    "$PYTHON_BIN" -m pip install -r requirements.txt
    "$PYTHON_BIN" -c "import numpy, sqlite3; print(f'[setup] numpy {numpy.__version__}, sqlite3 {sqlite3.sqlite_version}')"
    echo "[setup] 完成。运行: python3 run.py verify"
    exit 0
  fi
fi

# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python - <<'PY'
import numpy, sqlite3
print(f"[setup] 完成: numpy {numpy.__version__}, sqlite3 {sqlite3.sqlite_version}")
PY
echo "[setup] 完成。运行: source .venv/bin/activate && python run.py verify"
