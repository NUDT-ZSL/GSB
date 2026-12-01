#!/usr/bin/env bash
# GSB 地面保障时钟归一与因果判定内核：一键 生成 -> 整批重跑 -> 增量更新 -> 比对 -> 验收
# 仅依赖 Python 3 标准库。可重复执行（写入与去重均幂等）。
set -u
cd "$(dirname "$0")" || exit 1

PY="${PYTHON:-python3}"
ART="artifacts/pipeline"

echo "== [1/5] 运行固定种子样本生成器（seed=20261202） =="
"$PY" -m gsb.cli generate --root . --seed 20261202 || exit 1

echo "== [2/5] 整批重跑（data/batch_001 + data/batch_002，全新状态） =="
"$PY" -m gsb.cli run --data data --state "$ART/state_full" --out "$ART/out_full" || exit 1

echo "== [3/5] 增量更新：先摄入 batch_001，再追加 batch_002 =="
"$PY" -m gsb.cli run --batch data/batch_001 --state "$ART/state_inc" --out "$ART/out_inc" || exit 1
"$PY" -m gsb.cli run --batch data/batch_002 --state "$ART/state_inc" --out "$ART/out_inc" || exit 1

echo "== [4/5] 本地比对整批与增量输出（逐项一致性） =="
"$PY" -m gsb.cli compare "$ART/out_full" "$ART/out_inc" > "$ART/compare.json"
CMP_RC=$?
cat "$ART/compare.json"
if [ "$CMP_RC" -ne 0 ]; then
  echo "!! 整批与增量输出不一致（compare 退出码 $CMP_RC）" >&2
  exit 2
fi

echo "== [5/5] 依据内嵌真值执行验收 =="
"$PY" tests/verify.py
VERIFY_RC=$?

echo
echo "产物目录：$ART/out_full （整批）与 $ART/out_inc （增量）"
echo "验收报告：artifacts/verify_runs/verify_report.json"
exit "$VERIFY_RC"
