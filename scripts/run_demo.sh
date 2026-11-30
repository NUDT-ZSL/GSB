#!/usr/bin/env bash
# 端到端演示: SQLite 自检 -> 造数 -> 全量流水线 -> 增量快速/重训两条路径
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

WORK="${WORK:-work/demo}"
mkdir -p "$WORK"
DB="$WORK/events.db"
OUT="$WORK/out"

echo "== 1. SQLite 写入/查询自检 =="
python3 -m rec_pipeline.cli db-ping --db "$DB"

echo "== 2. 生成人工曝光日志 (含已知生成概率与脏数据) =="
python3 -m rec_pipeline.cli generate --out "$WORK/sample.jsonl" --n 1200 --inject-errors

echo "== 3. 全量训练 / 校准 / 评估 =="
python3 -m rec_pipeline.cli run \
  --log "$WORK/sample.jsonl" --db "$DB" --out "$OUT" \
  --config config/pipeline.json --batch-id batch-base

echo "== 4. 生成增量批次并验证两条路径 =="
EVAL_START=$(python3 - "$DB" <<'PY'
import json, sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
meta = json.loads(conn.execute(
    "SELECT value_json FROM run_meta WHERE key='split_meta'").fetchone()[0])
print(meta["eval_ts_range"][0] + 3600)
PY
)
python3 scripts/make_incremental_batch.py "$WORK/inc_fast.jsonl" \
  --n 200 --seed 55 --start-ts "$EVAL_START" --id-prefix fastinc
python3 -m rec_pipeline.cli incremental \
  --log "$WORK/inc_fast.jsonl" --db "$DB" --out "$OUT" \
  --config config/pipeline.json --batch-id batch-fast

python3 scripts/make_incremental_batch.py "$WORK/inc_drift.jsonl" \
  --n 150 --seed 456 --drift --start-ts "$EVAL_START" --id-prefix driftinc
python3 -m rec_pipeline.cli incremental \
  --log "$WORK/inc_drift.jsonl" --db "$DB" --out "$OUT" \
  --config config/pipeline.json --batch-id batch-drift

echo "== 5. 验收测试 =="
python3 tests/acceptance_test.py

echo "演示完成, 产物位于 $OUT"
