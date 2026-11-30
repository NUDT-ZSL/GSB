#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 scripts/generate_samples.py --out-dir samples
mkdir -p artifacts
python3 -m scheduler validate \
  --config samples/declarations.json \
  --requests samples/requests.json \
  --changes samples/config_changes.json \
  > artifacts/validation.json

python3 -m scheduler run \
  --config samples/declarations.json \
  --requests samples/requests.json \
  --out-dir artifacts/full \
  > artifacts/full_command.json

python3 -m scheduler incremental \
  --config samples/declarations.json \
  --base-requests samples/requests_base.json \
  --append-requests samples/requests_append.json \
  --changes samples/config_changes.json \
  --out-dir artifacts/incremental \
  > artifacts/incremental_command.json

python3 -m unittest discover -s tests -v 2>&1 | tee artifacts/test_results.txt

python3 - <<'PY'
import json
from pathlib import Path

payload = json.loads(Path("artifacts/incremental/incremental_compare.json").read_text())
if not payload["consistent"]:
    raise SystemExit(f"incremental comparison failed: {payload['first_divergence']}")
print("incremental comparison: consistent")
PY
