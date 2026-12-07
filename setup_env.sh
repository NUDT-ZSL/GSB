#!/usr/bin/env bash
# 准备 Linux (WSL Ubuntu) 上的 Python 运行环境并确保 NumPy 可用。
# 运行时分析全部离线；本脚本仅在缺少 NumPy 时访问 PyPI 安装依赖。
set -euo pipefail

cd "$(dirname "$0")"

echo "[setup] 操作系统: $(uname -srm)"
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  echo "[setup] 发行版: ${PRETTY_NAME:-unknown}"
fi

PYTHON_BIN="${PYTHON:-python3}"
echo "[setup] Python: $($PYTHON_BIN --version 2>&1) @ $(command -v "$PYTHON_BIN")"

if "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
  "$PYTHON_BIN" - <<'PY'
import numpy as np
print(f"[setup] NumPy 已可用: {np.__version__} @ {np.__file__}")
PY
else
  echo "[setup] 未检测到 NumPy，开始安装 requirements.txt ..."
  "$PYTHON_BIN" -m pip install --upgrade pip
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi

"$PYTHON_BIN" - <<'PY'
import wave, csv, json, hashlib, shutil
import numpy as np
print("[setup] 标准库(wave/csv/json/hashlib)与 NumPy 导入检查通过")
print(f"[setup] NumPy 版本: {np.__version__}")
PY

echo "[setup] 环境准备完成。可执行: bash run_all.sh"
