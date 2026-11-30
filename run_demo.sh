#!/usr/bin/env bash
# 一键端到端演示：合成首帧 -> 生成 -> 重复一致性 -> 增量重算 -> 日志重放 -> 异常校验
set -euo pipefail

SEED="${SEED:-42}"
FRAMES="${FRAMES:-12}"
SAMPLE_DIR="sample_data"
OUT_DIR="output"
TEXT="猫从坐姿起身向画面右侧行走并转头，持续12帧"

echo "== 1. 生成固定种子合成首帧 =="
python3 scripts/generate_sample_data.py --seed "${SEED}" --out "${SAMPLE_DIR}"
IMAGE="${SAMPLE_DIR}/first_frame_seed${SEED}.png"

echo "== 2. 首次生成 =="
python3 run_pipeline.py generate --image "${IMAGE}" --text "${TEXT}" \
    --seed "${SEED}" --frames "${FRAMES}" --out "${OUT_DIR}"

echo "== 3. 相同种子重复生成（字节级一致性） =="
python3 run_pipeline.py generate --image "${IMAGE}" --text "${TEXT}" \
    --seed "${SEED}" --frames "${FRAMES}" --out "output_repeat"

echo "== 4. 帧数增加触发增量重算 =="
python3 run_pipeline.py generate --image "${IMAGE}" --text "${TEXT}" \
    --seed "${SEED}" --frames "$((FRAMES + 4))" --out "${OUT_DIR}"

echo "== 5. 从日志重放并校验 =="
python3 run_pipeline.py replay --log "${OUT_DIR}/generation_log.json"

echo "演示完成，产物位于 ${OUT_DIR}/ 与 output_repeat/"
