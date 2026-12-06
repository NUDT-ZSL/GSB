#!/usr/bin/env bash
# 端到端演示：自检 -> 固定种子生成(逐字节校验) -> 验收批次 -> 参数调整批次 -> 跨批次比较。
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
MANIFEST="data/generated/bee_seed20261207/manifest.json"

echo "== [1/5] 确定性/COLA 自检 =="
"$PY" run_analysis.py selftest

echo "== [2/5] 生成三场景成对 PCM 并做重跑逐字节比对 =="
"$PY" generate_audio.py --seed 20261207 --check

echo "== [3/5] 运行重建分析 + 真值验收（批次 b01_default） =="
"$PY" run_analysis.py acceptance "$MANIFEST" --batch-id b01_default

echo "== [4/5] 参数调整批次：高频目标带上界 7600 -> 6800Hz（批次 b02_band6800） =="
"$PY" run_analysis.py run "$MANIFEST" --batch-id b02_band6800 \
  --set bands.high.hi_hz=6800

echo "== [5/5] 同一录音跨批次谱失真/增益比较 =="
"$PY" run_analysis.py compare --batch-a b01_default --batch-b b02_band6800 \
  --recording swarm_pulse

"$PY" run_analysis.py list-batches --batch-root batches
echo "演示完成：证据见 batches/b01_default/、batches/b02_band6800/，比较见 batches/_comparisons/"
