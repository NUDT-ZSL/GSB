#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON:-python3}"
SEGMENTS="${SEGMENTS:-2500}"
QUARTERS="${QUARTERS:-12}"
SEED="${SEED:-20261212}"
OUT="${OUT:-artifacts/full-benchmark}"

"$PYTHON_BIN" main.py generate --out "$OUT/data" --segments "$SEGMENTS" --quarters "$QUARTERS" --seed "$SEED"

START_NS="$(date +%s%N)"
"$PYTHON_BIN" main.py run \
  --input "$OUT/data" \
  --output "$OUT/run" \
  --db "$OUT/coastal_review.db" \
  --seed "$SEED" || true
END_NS="$(date +%s%N)"

"$PYTHON_BIN" - <<PY
import json
from pathlib import Path
out = Path("$OUT/run")
metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
resource = json.loads((out / "resource.json").read_text(encoding="utf-8"))
elapsed_wall = ($END_NS - $START_NS) / 1e9
resource["wall_elapsed_seconds"] = round(elapsed_wall, 3)
(out / "resource.json").write_text(json.dumps(resource, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({
    "passes": metrics.get("passes"),
    "checks": metrics.get("checks"),
    "macro_f1": metrics["classification"]["macro_f1"],
    "erosion_recall": metrics["classification"]["erosion_recall"],
    "stable_recall": metrics["classification"]["stable_recall"],
    "disagreement_ratio": metrics["disagreement"]["ratio"],
    "ranking_coverage": metrics["ranking"]["top_error_coverage_all_errors_ceil"],
    "attribution_consistency": metrics["attribution"]["consistency"],
    "resource": resource,
}, ensure_ascii=False, indent=2))
PY
