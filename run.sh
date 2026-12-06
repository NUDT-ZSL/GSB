#!/usr/bin/env bash
# 一键：重新生成固定种子样本 -> 裁决 -> 独立验收核对 -> 单元测试
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
SEED="${SEED:-20261206}"
INPUT="${INPUT:-data/sample}"
OUTPUT="${OUTPUT:-output/sample}"

echo "== [1/4] 生成固定种子样本 (seed=${SEED}) =="
"$PYTHON" -m gsb_kernel generate --out "$INPUT" --seed "$SEED"

echo "== [2/4] 执行裁决内核 =="
"$PYTHON" -m gsb_kernel run --input "$INPUT" --output "$OUTPUT"

echo "== [3/4] 独立验收核对 =="
"$PYTHON" scripts/acceptance_check.py --input "$INPUT" --output "$OUTPUT" | tail -5

echo "== [4/4] 单元测试 =="
"$PYTHON" -m unittest discover -s tests -p "test_*.py"

echo "全部完成：账目位于 $OUTPUT"
