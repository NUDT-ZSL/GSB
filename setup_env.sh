#!/usr/bin/env bash
# 在 WSL Ubuntu 上准备 Python 3 运行环境并安装 NumPy 与 PyTorch。
set -euo pipefail

cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "[1/4] 检查 Python 3 ..."
"${PYTHON_BIN}" --version

if [ ! -d ".venv" ]; then
  echo "[2/4] 创建虚拟环境 .venv ..."
  "${PYTHON_BIN}" -m venv .venv
else
  echo "[2/4] 虚拟环境 .venv 已存在，跳过创建"
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "[3/4] 升级 pip 并安装 NumPy / PyTorch(CPU) ..."
python -m pip install --upgrade pip
python -m pip install "numpy>=2.0"
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu

echo "[4/4] 验证导入 ..."
python - <<'PY'
import numpy as np
import torch
print("numpy", np.__version__)
print("torch", torch.__version__, "cuda_available=", torch.cuda.is_available())
assert hasattr(torch, "argsort")
print("环境准备完成")
PY

echo "运行管线: python run_pipeline.py"
echo "运行验收: python tests/test_acceptance.py"
