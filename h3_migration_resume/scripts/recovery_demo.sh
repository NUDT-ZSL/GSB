#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

SEED="${SEED:-20261207}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/h3-recovery-demo.XXXXXX")"
DATA_DIR="$WORK/dataset"
OUTPUT_DIR="$WORK/result"
STATE_DIR="$OUTPUT_DIR/state"

echo "恢复演练工作目录: $WORK"
python3 -m h3_resume.cli generate --seed "$SEED" --out "$DATA_DIR" >/dev/null

set +e
python3 -m h3_resume.cli \
  analyze \
  --input "$DATA_DIR" \
  --output "$OUTPUT_DIR" \
  --state-dir "$STATE_DIR" \
  --no-verify \
  --fault-after-migration "mig-conn-0001-001" \
  >"$WORK/first-run.log" 2>&1
FIRST_RC=$?
set -e

echo "强制终止阶段退出码: $FIRST_RC（SIGKILL 被 shell 记录为 137）"
test "$FIRST_RC" -eq 137

echo "--- 崩溃后已提交的存储统计 ---"
python3 -m h3_resume.cli store-stats --state-dir "$STATE_DIR"

echo "--- 重新启动并从提交记录继续 ---"
python3 -m h3_resume.cli analyze \
  --input "$DATA_DIR" \
  --output "$OUTPUT_DIR" \
  --state-dir "$STATE_DIR"

python3 -m h3_resume.cli verify --input "$DATA_DIR" --output "$OUTPUT_DIR"

echo "--- 恢复后存储统计 ---"
python3 -m h3_resume.cli store-stats --state-dir "$STATE_DIR"

python3 - <<PY
import sqlite3

db = "$STATE_DIR/h3_resume.sqlite3"
connection = sqlite3.connect(db)
migration_count = connection.execute("SELECT COUNT(*) FROM migrations").fetchone()[0]
verdict_count = connection.execute("SELECT COUNT(*) FROM stream_verdicts").fetchone()[0]
completed_count = connection.execute(
    "SELECT COUNT(*) FROM connections WHERE status='completed'"
).fetchone()[0]
print(f"SQLite 核对: migrations={migration_count}, verdicts={verdict_count}, completed={completed_count}")
assert migration_count == 6
assert verdict_count == 17
assert completed_count == 6
PY

echo "RECOVERY_DEMO_PASS: $WORK"
