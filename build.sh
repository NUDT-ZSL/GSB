#!/usr/bin/env bash
# 新工作区一键构建/自检：生成数据 → 单元测试 → 全矩阵验收（含资源测量）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
"$PYTHON_BIN" -c "import numpy, torch"
bash scripts/generate_data.sh
"$PYTHON_BIN" -m pytest -q
"$PYTHON_BIN" -m rootbatch.acceptance --data-root data --out artifacts/rootbatch-acceptance
