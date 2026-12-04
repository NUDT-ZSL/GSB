#!/usr/bin/env bash
# 运行全部验收检查（几何已知值、合成确定性、人工夹具、全流程不变量、GT 核对、双跑一致性）。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"
exec python3 tests/run_checks.py "$@"
