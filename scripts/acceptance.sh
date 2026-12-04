#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"

echo "[1/8] 检查 Python 与 SQLite 标准库"
"$PYTHON_BIN" - <<'PY'
import sqlite3
import sys
print(sys.version.replace("\n", " "))
print("sqlite", sqlite3.sqlite_version)
PY

echo "[2/8] 编译全部模块"
"$PYTHON_BIN" -m compileall -q retail_backfill tests

echo "[3/8] 运行单元测试"
"$PYTHON_BIN" -m unittest discover -s tests -v

echo "[4/8] 生成固定种子样本"
"$PYTHON_BIN" -m retail_backfill.cli generate-sample --out samples/generated --seed 20261205

echo "[5/8] 生成持有视图、落后矩阵和批次计划"
"$PYTHON_BIN" -m retail_backfill.cli inspect --input samples/generated
"$PYTHON_BIN" -m retail_backfill.cli analyze --input samples/generated --workdir runtime
"$PYTHON_BIN" -m retail_backfill.cli plan --input samples/generated --output runtime/reports/batch_plan.json

echo "[6/8] 执行主流水线并校验诊断"
"$PYTHON_BIN" -m retail_backfill.cli run --input samples/generated --workdir runtime/main --restart
"$PYTHON_BIN" -m retail_backfill.cli diagnose --workdir runtime/main --validate

echo "[7/8] 注入四类故障并核对稳定业务码"
"$PYTHON_BIN" -m retail_backfill.cli fault-check --workdir runtime/fault-check

echo "[8/8] 端到端验收（SIGINT、续跑、版本不匹配重算）"
"$PYTHON_BIN" -m retail_backfill.cli acceptance
bash scripts/interrupt_recovery_demo.sh

echo "ALL_SCRIPT_CHECKS_OK"
