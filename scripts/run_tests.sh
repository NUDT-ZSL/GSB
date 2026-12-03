#!/usr/bin/env bash
# 运行端到端冒烟测试与 Tk 界面自检。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"
# shellcheck source=tk_env.sh
source "${SCRIPT_DIR}/tk_env.sh" 2>/dev/null || true
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "===== 1/2 端到端冒烟/验收测试 ====="
"${PYTHON_BIN}" tests/smoke_test.py

echo "===== 2/2 Tkinter 界面构建自检 ====="
"${PYTHON_BIN}" -m am_transfer.cli demo --selftest
echo "ALL_TESTS_OK"
