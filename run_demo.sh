#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "== 1. 生成固定种子样本并执行完整迁移流程 =="
"$PYTHON_BIN" main.py run --reset

echo "== 2. 独立验收器重算并对账 =="
"$PYTHON_BIN" verify.py

echo "== 3. 内置单元/端到端自检 =="
"$PYTHON_BIN" selftest.py

echo "全部演示与验收步骤通过。"
