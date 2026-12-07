#!/usr/bin/env bash
# 一键验收：生成固定样本 -> 端到端 demo（含基准核对/增量一致/稳定性/SQLite 回读）
# -> 运行 unittest 套件。任一步失败即非零退出。
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== [1/3] 环境与标准库检查 =="
python3 - <<'PY'
import sqlite3, http.server, json, argparse, unittest, urllib.request
print("python ok, sqlite", sqlite3.sqlite_version)
PY

echo "== [2/3] 生成固定种子样本与人工标注基准 =="
python3 run.py generate

echo "== [3/3] 端到端验收演示 + 测试套件 =="
python3 run.py demo
python3 -m unittest discover -s tests

echo "ALL ACCEPTANCE CHECKS PASSED"
