#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
OUT="${OUT:-data}"

# 生成 edge/base/triple 序列、确定性模型束，以及逐条独立 NumPy 前向参照。
"$PYTHON_BIN" -m rootbatch.generate --out "$OUT"
