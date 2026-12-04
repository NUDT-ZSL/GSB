#!/usr/bin/env bash
# 环境准备：检查/安装 NumPy、Pillow 与 Tkinter 运行库。
# 在本工作区已验证的环境中，PATH 中的 python3 已自带全部依赖。
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"

# 解析具备 numpy/Pillow/tkinter 的解释器（可用 PYTHON 环境变量覆盖）
# shellcheck source=scripts/_env.sh
source scripts/_env.sh
echo "使用 Python: $($PY --version 2>&1) @ $(command -v "$PY" || echo "$PY")"

"$PY" -m pip install -r requirements.txt

if "$PY" -c "import tkinter" >/dev/null 2>&1; then
  echo "Tkinter: OK ($("$PY" -c 'import tkinter; print(tkinter.TkVersion)'))"
else
  echo "WARN: 当前 Python 缺少 tkinter。" >&2
  echo "      系统 Python 请安装运行库: sudo apt-get update && sudo apt-get install -y python3-tk" >&2
  if sudo -n true 2>/dev/null; then
    sudo apt-get update
    sudo apt-get install -y python3-tk
  else
    echo "      （当前账户无法免密 sudo，已跳过自动安装；可手动执行上述 apt 命令）" >&2
  fi
fi

"$PY" -c "import numpy, PIL, tkinter; print('依赖检查通过: numpy', numpy.__version__, '| Pillow', PIL.__version__)"
echo "环境准备完成。"
