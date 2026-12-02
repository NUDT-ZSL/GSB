#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 -m canopy_kernel.cli reconcile \
  --baseline samples/baseline_snapshot.json \
  --logs samples/transaction_log.json \
  --output-dir "${1:-output/run}" \
  --order "${2:-input}" \
  --seed 20261203
