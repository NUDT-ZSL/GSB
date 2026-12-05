#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

PYTHON_BIN="${PYTHON:-python3}"

echo "[1/5] 编译检查"
"${PYTHON_BIN}" -m compileall -q greenhouse_gray main.py tests

echo "[2/5] 生成固定种子样本（干净 + 故障注入）"
"${PYTHON_BIN}" main.py generate --both

echo "[3/5] 运行干净样本并逐条核对内嵌真值"
"${PYTHON_BIN}" main.py verify --input samples/default --output output/default

echo "[4/5] 运行故障注入样本，验证缺失/重复定位"
"${PYTHON_BIN}" main.py run --input samples/fault_demo --output output/fault_demo

echo "[5/5] 单元测试与独立验收脚本"
"${PYTHON_BIN}" -m unittest discover -s tests -v
"${PYTHON_BIN}" tools/acceptance_check.py --sample samples/default --output output/default

echo
echo "演示完成。可执行账目回溯，例如："
echo "  python3 main.py query --terminal GH-T-013 --format table"
echo "  python3 main.py query --batch 1 --ledger output/fault_demo/ledger.sqlite3 --format table"
