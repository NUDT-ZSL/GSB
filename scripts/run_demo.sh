#!/usr/bin/env bash
# One-command acceptance pipeline for the mountain-rescue receiver kernel.
#
#   bash scripts/run_demo.sh
#
# Stages:
#   1. environment check (Python 3 + stdlib sqlite3)
#   2. fixed-seed generator -> send records + network event truth
#   3. main reassembly kernel -> SQLite state + main report
#   4. independent reference reassembler -> reference report
#   5. field-by-field comparison + injected-truth cross check
#   6. SQLite restart/crash continuation verification + unit test suite
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
CONFIG="configs/default.json"

echo "== [1/6] environment check =="
bash scripts/check_env.sh

echo "== [2/6] generate fixed-seed trace (seed/loss/reorder/dup) =="
"$PYTHON" -m rescue generate --config "$CONFIG"

echo "== [3/6] run main recovery kernel (fresh SQLite state) =="
"$PYTHON" -m rescue run --config "$CONFIG" --fresh \
    --report data/output/main_report.json

echo "== [4/6] run independent reference reassembler =="
"$PYTHON" -m rescue reference --config "$CONFIG" \
    --report data/output/reference_report.json

echo "== [5/6] compare main vs reference and cross-check injection truth =="
"$PYTHON" -m rescue compare \
    --main data/output/main_report.json \
    --reference data/output/reference_report.json \
    --out data/output/comparison.json \
    --truth data/generated/truth_summary.json

echo "== [6/6] verify SQLite restart continuation and run unit tests =="
"$PYTHON" -m rescue verify-restart --config "$CONFIG" \
    --report data/output/restart_verification.json
"$PYTHON" -m unittest discover -s tests -t .

cat <<'EOF'

ALL ACCEPTANCE CHECKS PASSED

Key artefacts (under the repository root):
  configs/default.json                     fixed preset (seed/W/RTO/max-timeouts)
  data/generated/send_records.jsonl        terminal send records (seq/payload/send time)
  data/generated/network_events.jsonl       arrival trace / network event truth
  data/generated/truth_summary.json        injected lost/duplicate/reorder ground truth
  data/state/rescue.db                     persistent window/holes/requests/audit state
  data/output/main_report.json             main kernel session statistics
  data/output/reference_report.json        independent oracle report
  data/output/comparison.json              per-seq diff result (match=true)
  data/output/restart_verification.json    restart + crash continuation evidence
  data/restart_check/                      isolated restart/crash databases and reports

Manual entry points:
  python3 -m rescue run --config configs/default.json --verbose
  python3 -m rescue snapshot --db data/state/rescue.db --out data/output/db_snapshot.json
  make test
EOF
