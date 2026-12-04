#!/usr/bin/env bash
# One-command reproduction: prepare the fixed batch, run the full review
# pipeline, run unit tests and the acceptance harness.  Offline; only NumPy.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

PY="${PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3)"
fi
export PYTHONPATH="$PROJECT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

echo "== Python interpreter: $PY"
"$PY" -c "import numpy; print('numpy', numpy.__version__)"

echo "== [1/4] (re)write declared config and generate fixed batch -> data/batch_v1"
"$PY" -c "from legal_aid_review.sample_builder import write_config_template; write_config_template('config/batch_config.json')"
"$PY" -m legal_aid_review.cli generate --config config/batch_config.json --out data/batch_v1

echo "== [2/4] run validation + feature/voiceprint/alignment/phoneme/report pipeline"
"$PY" -m legal_aid_review.cli run --batch data/batch_v1 --out output/report

echo "== [3/4] unit tests"
"$PY" -m unittest discover -s tests -v

echo "== [4/4] acceptance checks (embedded labels + anomaly fixtures)"
"$PY" -m legal_aid_review.cli accept --batch data/batch_v1

echo
echo "DONE. Administrator report: $PROJECT_ROOT/output/report/report.md"
echo "Filter review items, e.g.:"
echo "  $PY -m legal_aid_review.cli query --report output/report/report.json --review-only --speaker C02"
