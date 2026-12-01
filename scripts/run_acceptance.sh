#!/usr/bin/env bash
# Run the hand-built graph acceptance suite plus pytest.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"
"$PY" -c "import numpy" 2>/dev/null || "$PY" -m pip install -r requirements.txt

echo "== acceptance checks (writes artifacts/acceptance_report.json) =="
"$PY" -m skillrec.acceptance

echo "== pytest =="
"$PY" -m pytest tests -q
