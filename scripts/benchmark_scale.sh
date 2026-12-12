#!/usr/bin/env bash
# 全规模资源与指标核验：生成 400/2000 条数据集（含 1-5 小时 PCM），
# 以独立进程运行核算（resource.json 记录墙钟与峰值 RSS），再复算验收。
# 用法: bash scripts/benchmark_scale.sh [preset]   # preset: medium(400) | full(2000)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
PRESET="${1:-full}"
TAG="${TAG:-$PRESET}"
IN="data/$TAG"
OUT="artifacts/$TAG-run"
REPORT="reports/$TAG"

mkdir -p "$REPORT"

echo "== generate ($PRESET -> $IN) =="
"$PYTHON" main.py generate --out "$IN" --preset "$PRESET" --seed "${SEED:-20261212}"

echo "== run pipeline (separate process; timing in $OUT/resource.json) =="
START="$(date +%s)"
"$PYTHON" main.py run --input "$IN" --out "$OUT" --batch-id "$TAG-$(date +%Y%m%d%H%M%S)"
END="$(date +%s)"
echo "outer wall: $((END-START))s"

echo "== acceptance recompute =="
"$PYTHON" main.py check --input "$IN" --out "$OUT"

cp "$OUT/acceptance.json" "$REPORT/acceptance.json"
cp "$OUT/summary.json" "$REPORT/summary.json"
cp "$OUT/resource.json" "$REPORT/resource.json"
cp "$IN/generation_manifest.json" "$REPORT/manifest.json"
echo "BENCHMARK_DONE reports -> $REPORT"
