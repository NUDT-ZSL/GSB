#!/usr/bin/env bash
# 模拟档案管理员对误差清单标记页面的人工复核裁决（裁决为追加留痕，绑定当前掩膜版本）。
# 注意：裁决记录只追加；重复运行会产生新的裁决记录，检索库以每页最新裁决为准。
set -euo pipefail
cd "$(dirname "$0")"

./run.sh review P01_seal_on_stroke \
  --decision accept \
  --reviewer "林岚（步道维护档案管理员）" \
  --reason "逐页回看 v1 各层：印章 IoU≈0.996 完整；长横笔画两侧方向连续，插值段同粗、端点衔接无断裂；重建文字可辨认，背景无红痕，同意入检索库。"

./run.sh review P04_whole_stroke_hidden \
  --decision reject \
  --reviewer "林岚（步道维护档案管理员）" \
  --reason "章内短横整笔被朱红印面完全覆盖且无两侧连续性证据；内部孤立脊候选置信度低，重建段无法确认与原笔迹一致；按入库规则不可采信，禁止进入检索库，退回补拍/人工誊录。"

./run.sh reviews
./run.sh search
./run.sh verify

echo "[review-demo] 台账: output/review/review_ledger.md"
echo "[review-demo] 检索库清单: output/search/search_manifest.json"
