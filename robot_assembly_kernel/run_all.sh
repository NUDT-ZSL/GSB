#!/usr/bin/env bash
# 一键复现：生成固定种子样本 -> 运行内核 -> 单元/手算测试 -> 独立参考核对。
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
SEED="${SEED:-20261203}"

echo "== [1/4] 生成固定种子样本 (seed=$SEED) =="
"$PYTHON" generate_sample.py --seed "$SEED" --out data/sample

echo "== [2/4] 运行预测-回滚内核 =="
"$PYTHON" run_kernel.py --input data/sample --output results/result.json

echo "== [3/4] 运行 unittest（含手算边界样本） =="
"$PYTHON" -m unittest discover -s tests -v

echo "== [4/4] 独立参考预测器逐时刻核对 =="
"$PYTHON" tests/verify_reference.py data/sample results/result.json

echo "ALL CHECKS PASSED"
