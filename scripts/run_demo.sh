#!/usr/bin/env bash
# 一键演示：固定种子生成样本 -> 全量求解与持久化 -> 查询首位推荐证据 -> 列出快照版本。
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
CONFIG="${CONFIG:-configs/sample_config.json}"
STORE="${STORE:-STORE-GZ-001}"
SESSION="${SESSION:-S001}"

echo "== 1/4 生成固定种子样本 =="
"$PYTHON" -m store_interest.cli generate --config "$CONFIG" --store "$STORE"

echo "== 2/4 装载/兴趣/召回/重排/持久化 =="
mkdir -p output
"$PYTHON" -m store_interest.cli run --config "$CONFIG" --store "$STORE" | tee output/demo_run.txt

TOP_PRODUCT="$("$PYTHON" - <<'PY'
import json, sqlite3
from pathlib import Path
cfg = json.loads(Path("configs/sample_config.json").read_text(encoding="utf-8"))
db = Path(cfg["paths"]["db_path"])
conn = sqlite3.connect(str(db))
row = conn.execute(
    "SELECT r.product_id FROM recommendations r "
    "JOIN snapshots s ON s.snapshot_id=r.snapshot_id "
    "WHERE s.session_id=? AND s.is_current=1 ORDER BY r.rec_rank LIMIT 1",
    ("S001",),
).fetchone()
print(row[0] if row else "")
PY
)"

echo "== 3/4 查询会话 $SESSION 首位推荐 $TOP_PRODUCT 的降序证据 =="
"$PYTHON" -m store_interest.cli evidence --config "$CONFIG" --store "$STORE" \
  --session-id "$SESSION" --product-id "$TOP_PRODUCT"

echo "== 4/4 快照版本回查 =="
"$PYTHON" -m store_interest.cli snapshots --config "$CONFIG" --store "$STORE"

echo "演示完成。报告: output/reports/ ；数据库: output/store_interest.db"
