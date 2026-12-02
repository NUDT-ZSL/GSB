#!/usr/bin/env bash
# 一键端到端演示：生成样本 -> 装载检查 -> 全量推演 -> 增量重推对照 -> 验收
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
export PYTHONPATH="${ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
SEED="${SEED:-20261203}"

echo "== 1/5 确定性生成样本（seed=$SEED） =="
python3 -m puzzle_kernel.cli generate --out samples/generated --seed "$SEED"

echo "== 2/5 装载一致性检查 =="
python3 -m puzzle_kernel.cli check --sample samples/generated
python3 -m puzzle_kernel.cli check --sample samples/mutex >/dev/null
python3 -m puzzle_kernel.cli check --sample samples/reset_swallow >/dev/null
python3 -m puzzle_kernel.cli check --sample samples/hand_graph >/dev/null
if python3 -m puzzle_kernel.cli check --sample samples/bad_all >/dev/null 2>&1; then
  echo "bad_all 应当装载失败，但通过了"; exit 1
else
  echo "bad_all 按预期被拒绝（业务错误码齐全）"
fi

echo "== 3/5 全量推演与记录写出 =="
python3 -m puzzle_kernel.cli full --sample samples/generated --out records/full_generated.json
python3 -m puzzle_kernel.cli full --sample samples/mutex --out records/full_mutex.json --quiet
python3 -m puzzle_kernel.cli full --sample samples/reset_swallow --out records/full_reset_swallow.json --quiet
python3 -m puzzle_kernel.cli full --sample samples/hand_graph --out records/full_hand_graph.json --quiet

echo "== 4/5 局部调整增量推演 + 调整后全量对照 =="
python3 -m puzzle_kernel.cli incremental \
  --sample samples/generated \
  --base records/full_generated.json \
  --adjustments samples/generated/adjustments.json \
  --out records/incremental_generated.json \
  --patched-out samples/generated_patched
python3 -m puzzle_kernel.cli full --sample samples/generated_patched \
  --out records/full_generated_patched.json --quiet

echo "== 5/5 内置验收（92 项检查） =="
python3 tests/acceptance_check.py

echo "DEMO OK：记录见 records/，验收产物见 records/acceptance/"
