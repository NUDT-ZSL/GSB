#!/usr/bin/env bash
# 生成固定种子样本并把脚本化操作序列管道送入交互内核（标准输入入口）。
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON:-python3}"
SEED="${SEED:-20261203}"

echo "== 1/2 生成固定种子数据集 (seed=$SEED) =="
"$PYTHON_BIN" -m anatomy_kernel.generate --out data --seed "$SEED"

echo "== 2/2 运行交互演示（ops.jsonl -> stdin） =="
cat data/ops.jsonl | "$PYTHON_BIN" -m anatomy_kernel.cli \
  --hierarchy data/anatomy_hierarchy.json \
  --report work/report.json \
  --markdown work/report.md \
  --snapshot-dir work/snapshots
