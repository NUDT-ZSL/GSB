#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"

"$PYTHON_BIN" -m lab_dispatch check-env

"$PYTHON_BIN" -m lab_dispatch generate --config config/default.json
HASH_BEFORE="$(sha256sum data/events.jsonl | awk '{print $1}')"
"$PYTHON_BIN" -m lab_dispatch generate --config config/default.json
HASH_AFTER="$(sha256sum data/events.jsonl | awk '{print $1}')"
if [ "$HASH_BEFORE" != "$HASH_AFTER" ]; then
  echo "确定性事件流重复生成哈希不一致: $HASH_BEFORE != $HASH_AFTER" >&2
  exit 1
fi
echo "确定性事件流两次生成哈希一致: $HASH_AFTER"

"$PYTHON_BIN" -m lab_dispatch run --config config/default.json > data/default_run.log
"$PYTHON_BIN" -m lab_dispatch verify --config config/default.json
"$PYTHON_BIN" -m lab_dispatch reconcile --config config/default.json > data/default_reconcile.txt
"$PYTHON_BIN" -m lab_dispatch audit --config config/default.json --db data/dispatch.sqlite3 --limit 12 > data/default_audit.txt
"$PYTHON_BIN" -m lab_dispatch query candidates --config config/default.json --shard SHARD-UPLOAD --at 560 --limit 20 > data/default_candidates.txt

"$PYTHON_BIN" -m lab_dispatch run --config config/manual_switch.json > data/manual_run.log
"$PYTHON_BIN" -m lab_dispatch verify --config config/manual_switch.json
"$PYTHON_BIN" -m lab_dispatch reconcile --config config/manual_switch.json > data/manual_reconcile.txt
"$PYTHON_BIN" -m lab_dispatch query timeline --config config/manual_switch.json --shard SHARD-DUAL

"$PYTHON_BIN" -m unittest discover -s tests -v

echo "演示与验收全部通过。"
