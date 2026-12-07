#!/usr/bin/env bash
# 在 WSL Ubuntu / Linux 上准备 Python 运行环境：仅需 python3 与 NumPy；
# sqlite3、argparse、json、hashlib 均为 Python 标准库，无需额外安装。
set -euo pipefail
cd "$(dirname "$0")"

echo "[1/3] Python 版本:"
python3 --version

echo "[2/3] 检查 NumPy:"
if python3 -c "import numpy" 2>/dev/null; then
  python3 -c "import numpy as np; print('numpy', np.__version__, '已可用')"
else
  echo "未检测到 NumPy，开始安装 requirements.txt ..."
  python3 -m pip install -r requirements.txt
fi

echo "[3/3] 检查 sqlite3 标准库:"
python3 -c "import sqlite3; print('sqlite3', sqlite3.sqlite_version, '已可用')"

echo "环境准备完成。下一步：./run.sh 或 python3 verify_acceptance.py"
