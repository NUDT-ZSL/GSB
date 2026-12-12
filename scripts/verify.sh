#!/usr/bin/env bash
# 快速离线核验：单元测试 + 小样本端到端 生成->核算->验收。
# 用法: bash scripts/verify.sh [work_dir]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
WORK="${1:-artifacts/verify-demo}"

echo "== [1/2] unit tests =="
"$PYTHON" -m unittest discover -s tests -v

echo "== [2/2] small end-to-end acceptance ($WORK) =="
"$PYTHON" main.py demo --work "$WORK"

echo "VERIFY_OK: unit tests and small-batch acceptance passed"
