#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

SEED="${SEED:-20261207}"
DATA="$ROOT/sample_data/demo_seed_${SEED}"
export SEED
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

echo "== 1. Generate deterministic sample (seed=$SEED) =="
python3 -m spectral_kernel generate --output "$DATA" --seed "$SEED"

echo "== 2. Range read and SQLite account ledger =="
python3 -m spectral_kernel \
  read \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests.jsonl" \
  --ledger "$DATA/ledger.sqlite" \
  --output "$DATA/read_result.json"

echo "== 3. Key-by-key full-reference comparison =="
python3 -m spectral_kernel \
  compare \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests.jsonl" \
  --ledger "$DATA/ledger.sqlite" \
  --output "$DATA/comparison.json"

echo "== 4. Fixed-sample acceptance =="
python3 -m spectral_kernel \
  acceptance \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests.jsonl" \
  --ledger "$DATA/ledger.sqlite" \
  --output "$DATA/acceptance_report.json" \
  --comparison-output "$DATA/acceptance_comparison.json"

echo "== 5. Query SQLite run account =="
python3 -m spectral_kernel query-ledger --ledger "$DATA/ledger.sqlite" > "$DATA/ledger_runs.json"
python3 - <<'PY'
import json
from pathlib import Path
data = Path("sample_data") / f"demo_seed_{__import__('os').environ.get('SEED', '20261207')}"
runs = json.loads((data / "ledger_runs.json").read_text(encoding="utf-8"))["rows"]
latest = runs[0]
print("latest_run:", latest)
report = json.loads((data / "read_result.json").read_text(encoding="utf-8"))
print("read_summary:", report["summary"])
comparison = json.loads((data / "comparison.json").read_text(encoding="utf-8"))
print("comparison_totals:", comparison["totals"])
acceptance = json.loads((data / "acceptance_report.json").read_text(encoding="utf-8"))
print("acceptance:", {"ok": acceptance["ok"], "check_count": acceptance["check_count"], "failure_count": acceptance["failure_count"]})
PY

echo "== 6. Faulty request isolation (expected exit code 2) =="
set +e
python3 -m spectral_kernel \
  read \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests_faulty.jsonl" \
  --ledger "$DATA/faulty_ledger.sqlite" \
  --output "$DATA/faulty_read_result.json" \
  > "$DATA/faulty_stdout.json" 2> "$DATA/faulty_stderr.log"
FAULTY_RC=$?
set -e
cat "$DATA/faulty_stderr.log"
if [[ "$FAULTY_RC" -ne 2 ]]; then
  echo "Expected faulty-request exit code 2, got $FAULTY_RC" >&2
  exit 1
fi
echo "Faulty request isolation returned expected partial-failure code 2."
echo "DEMO_OK: $DATA"
