#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON:-python3}"

echo "==> 1. 固定种子生成样本与真值"
"$PYTHON_BIN" -m fishway_orchestrator.cli generate --seed 20261208

echo "==> 2. 首次运行编排并验收"
"$PYTHON_BIN" -m fishway_orchestrator.cli run --reset-state

echo "==> 3. 第二次运行验证重启幂等"
"$PYTHON_BIN" -m fishway_orchestrator.cli run

echo "==> 4. 运行标准库单元测试"
"$PYTHON_BIN" -m unittest discover -s tests -v

echo "==> 完成"
