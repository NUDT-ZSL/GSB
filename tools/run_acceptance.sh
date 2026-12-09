#!/usr/bin/env bash
# 一键验收：构建 C11 内核 -> 契约测试 -> 全量指标验收并刷新 reports/acceptance.*
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"

echo "=== [1/3] build ==="
bash build.sh

echo "=== [2/3] contract tests ==="
"$PYTHON_BIN" tests/test_contract.py 2>&1 | tee reports/contract-test.log

echo "=== [3/3] full acceptance gates ==="
"$PYTHON_BIN" tools/acceptance.py "$@"

echo "=== done: reports/acceptance.json / reports/acceptance.md ==="
