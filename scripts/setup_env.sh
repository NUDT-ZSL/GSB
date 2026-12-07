#!/usr/bin/env bash
# 准备/校验 Python 3 运行环境。本项目仅依赖标准库，无需 pip 安装任何包。
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"

echo "== Python 解释器 =="
command -v "$PYTHON"
"$PYTHON" --version

"$PYTHON" - <<'PY'
import sys
assert sys.version_info >= (3, 10), f"需要 Python >= 3.10，当前 {sys.version}"
import argparse, json, sqlite3, unittest, dataclasses, datetime, pathlib, hashlib  # noqa: F401
print("stdlib modules OK; sqlite3", sqlite3.sqlite_version)
PY

echo "== 编译检查 =="
"$PYTHON" -m compileall -q heat_reclaim tests run.py
echo "环境就绪：可运行 bash scripts/run_demo.sh 或 python3 run.py verify"
