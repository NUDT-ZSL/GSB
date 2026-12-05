#!/usr/bin/env bash
# 一键验收：内置真值/样本/一致性套件 + 标准库单元测试。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

PYTHON_BIN="${PYTHON:-python3}"

echo "==> [1/2] 内置验收（--verify）"
"${PYTHON_BIN}" run.py --verify

echo
echo "==> [2/2] 单元测试（unittest）"
"${PYTHON_BIN}" -m unittest discover -s tests -v

echo
echo "全部验收完成。"
