#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# 1. 固定种子生成样本（骨架/标记/文本/真值）
python3 generate_samples.py --data data/sample_jump

# 2. 运行完整流水线，写 output/ 与 motion_replay.db（同记录号再次运行会追加新版本）
python3 run_pipeline.py --data data/sample_jump --record-id JUMP-SAMPLE-001 \
  --db motion_replay.db --out output "$@"

echo
echo "完成。验收请运行：python3 verify_acceptance.py"
