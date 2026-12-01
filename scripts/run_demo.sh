#!/usr/bin/env bash
# 一键复现：生成固定种子样本 -> 对每个样本运行追踪 CLI -> 运行验收。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SEED="${SEED:-20261202}"
CONFIG="${CONFIG:-config/default.json}"
SAMPLES_DIR="data/samples"
OUTPUT_ROOT="output"

echo "== [1/3] 生成固定种子样本 (seed=$SEED) =="
python3 generate_samples.py --seed "$SEED" --output-dir "$SAMPLES_DIR"

echo "== [2/3] 运行轨迹恢复 CLI =="
for sample in sample_main case_exact_tolerance case_appearance_drift \
              case_crossing case_competition; do
  echo "--- $sample ---"
  python3 -m pipe_tracker.cli \
      --sample-dir "$SAMPLES_DIR/$sample" \
      --config "$CONFIG" \
      --output-dir "$OUTPUT_ROOT/$sample"
done

echo "== [3/3] 运行验收 =="
python3 verify_acceptance.py
