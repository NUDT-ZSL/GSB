#!/usr/bin/env bash
# 离线全流程演示：生成数据 -> 语义校验 -> 训练校准 -> 快照预测 -> 指纹拒绝
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== 1. 生成本地确定性演示数据 =="
python3 scripts/make_demo_data.py

echo "== 2. 独立语义校验（整型位掩码退出码） =="
python3 -m qc_proto.verify

echo "== 3. 训练：嵌入/原型/温度校准/拒识阈值，并导出快照 =="
python3 -m qc_proto.cli train \
  --classes data/classes.txt \
  --labeled data/labeled_manifest.csv \
  --target data/target_manifest.csv \
  --calibration data/calibration_manifest.csv \
  --cost-config data/cost.json \
  --snapshot-out out/snapshot.json \
  --report out/report.json

echo "== 4. 仅加载快照对同一批待分类图像做增量预测 =="
python3 -m qc_proto.cli snapshot-predict \
  --classes data/classes.txt \
  --labeled data/labeled_manifest.csv \
  --target data/target_manifest.csv \
  --snapshot out/snapshot.json \
  --report out/snapshot_prediction.json

echo "== 5. 指纹不一致时拒绝加载旧快照（预期退出码 2） =="
set +e
python3 -m qc_proto.cli snapshot-predict \
  --classes data/classes.txt \
  --labeled data/other_labeled.csv \
  --target data/target_manifest.csv \
  --snapshot out/snapshot.json \
  --report /tmp/qc_proto_should_fail.json
code=$?
set -e
if [[ $code -ne 2 ]]; then
  echo "指纹拒绝演示失败，实际退出码=$code" >&2
  exit 3
fi
echo "已按预期拒绝加载（退出码 2）"
echo "全部演示完成，产物见 out/"
