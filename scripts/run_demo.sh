#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m cellflow.cli verify-determinism
if python3 -m cellflow.cli list-batches | grep -q '"batch_version": "demo-v1"'; then
  echo "Batch demo-v1 already exists; reusing immutable SQLite records."
else
  python3 -m cellflow.cli run-all --batch-version demo-v1
fi
python3 -m cellflow.cli list-batches
python3 -m cellflow.cli query-track \
  --batch-version demo-v1 \
  --track-id T007 \
  --export-dir outputs/runs/demo-v1/track_replay/T007
