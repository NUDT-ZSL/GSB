#!/usr/bin/env bash
# 本机（WSL Ubuntu）Python 3 运行环境准备：安装 NumPy 与 SciPy。
#
# 用法：
#   bash setup_env.sh                 # 用当前 python3 安装依赖（推荐，与 `python main.py` 同一解释器）
#   PYTHON_BIN=/usr/bin/python3 bash setup_env.sh
#   CREATE_VENV=1 bash setup_env.sh   # 额外创建 .venv（需要 python3-venv / ensurepip）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "[setup] Python 解释器: $($PYTHON_BIN --version 2>&1) ($(command -v "$PYTHON_BIN"))"

# 1) 直接在将运行 main.py 的解释器中安装/核对依赖。
echo "[setup] 安装 NumPy / SciPy ..."
"$PYTHON_BIN" -m pip install --upgrade pip
"$PYTHON_BIN" -m pip install -r requirements.txt

"$PYTHON_BIN" - <<'PY'
import numpy, scipy
print(f"[setup] 依赖就绪: numpy {numpy.__version__} | scipy {scipy.__version__}")
PY

# 2) 可选：创建独立虚拟环境（标准 WSL Ubuntu 若缺少 ensurepip，
#    先执行：sudo apt update && sudo apt install -y python3-venv python3-pip）。
if [ "${CREATE_VENV:-0}" = "1" ]; then
  if [ ! -d ".venv" ]; then
    echo "[setup] 创建虚拟环境 .venv ..."
    if "$PYTHON_BIN" -m venv .venv; then
      # shellcheck disable=SC1091
      source .venv/bin/activate
      python -m pip install --upgrade pip
      python -m pip install -r requirements.txt
      python - <<'PY'
import numpy, scipy
print(f"[setup] .venv 依赖就绪: numpy {numpy.__version__} | scipy {scipy.__version__}")
PY
    else
      echo "[setup] 警告: venv 创建失败（WSL 可安装 python3-venv 后重试）；当前解释器依赖已可用。"
    fi
  fi
fi

echo "[setup] 完成。一键运行: python main.py all"
echo "[setup] 仅验收:       python main.py verify"
