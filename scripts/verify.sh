#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"
SELFCHECK_SEGMENTS="${SELFCHECK_SEGMENTS:-600}"
SELFCHECK_QUARTERS="${SELFCHECK_QUARTERS:-8}"
SELFCHECK_SEED="${SELFCHECK_SEED:-20261212}"

echo "[1/4] Python syntax compilation"
"$PYTHON_BIN" -m compileall -q coastal_review main.py tests

echo "[2/4] Unit and regression tests"
"$PYTHON_BIN" -m unittest discover -s tests -v

echo "[3/4] Generate deterministic self-check dataset and run acceptance"
"$PYTHON_BIN" main.py verify \
  --workdir artifacts/selfcheck \
  --segments "$SELFCHECK_SEGMENTS" \
  --quarters "$SELFCHECK_QUARTERS" \
  --seed "$SELFCHECK_SEED"

echo "[4/4] Verification report"
"$PYTHON_BIN" - <<'PY'
import json
from pathlib import Path
path = Path("artifacts/selfcheck/verification.json")
data = json.loads(path.read_text(encoding="utf-8"))
baseline = data["baseline"]
metrics = baseline["metrics"]
print("verification_ok:", data["ok"])
print("metrics_passes:", metrics["passes"])
print("macro_f1:", metrics["classification"]["macro_f1"])
print("erosion_recall:", metrics["classification"]["erosion_recall"])
print("stable_recall:", metrics["classification"]["stable_recall"])
print("disagreement_ratio:", metrics["disagreement"]["ratio"])
print("top_half_coverage:", metrics["ranking"]["top_error_coverage_all_errors_ceil"])
print("attribution_consistency:", metrics["attribution"]["consistency"])
print("resource:", baseline["resource"])
print("resource_gate:", baseline["resource_gate"])
if data.get("invariance"):
    print("invariance_passed:", data["invariance"]["all_passed"])
    for name, result in data["invariance"]["variants"].items():
        print(f"  {name}: passed={result['passed']} decisions={result['decision_changes']} order_exact={result['disagreement_order_exact']}")
if not data["ok"]:
    raise SystemExit(1)
PY

echo "VERIFY_OK"
