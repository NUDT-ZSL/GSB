#!/usr/bin/env bash
# 本机（WSL Ubuntu / Linux）离线组件环境准备：
# 1) 检查 Python 3；2) 确认 sqlite3 标准库与 SQLite 引擎；3) 安装 NumPy。
# 用法：bash setup.sh
set -euo pipefail

PY="${PYTHON:-python3}"

echo "== Python =="
"$PY" --version

echo "== sqlite3 标准库 =="
"$PY" - <<'PYCHECK'
import sqlite3
print("sqlite3 module OK, SQLite engine:", sqlite3.sqlite_version)
PYCHECK

echo "== NumPy =="
if "$PY" -c "import numpy" 2>/dev/null; then
  "$PY" -c "import numpy as np; print('NumPy already available:', np.__version__)"
else
  "$PY" -m pip install --upgrade pip
  "$PY" -m pip install -r requirements.txt
fi

echo "== 环境就绪 =="
echo "下一步：python3 run_demo.py   # 生成样本并运行全部场景"
echo "验收：  python3 verify.py     # 25 项独立复算/一致性检查"
