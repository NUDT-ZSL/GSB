#!/usr/bin/env bash
# Offline entry point for WSL Ubuntu: generate -> detect -> persist -> read back.
set -euo pipefail

cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
SEED="${SEED:-20240607}"
SENSITIVITY="${SENSITIVITY:-balanced}"
DB="artifacts/flow_cpd.sqlite"

"$PYTHON" -c "import numpy" 2>/dev/null || {
    echo "NumPy not found; install with: $PYTHON -m pip install numpy" >&2
    exit 1
}

mkdir -p artifacts

echo "== [1/3] generate fixed-seed sample (seed=$SEED) =="
"$PYTHON" -m flow_cpd.cli generate --seed "$SEED"

echo "== [2/3] detect, classify, cross-reference and persist =="
"$PYTHON" -m flow_cpd.cli detect \
    --seed "$SEED" --sensitivity "$SENSITIVITY" --db "$DB"

echo "== [3/3] list batches and read back evidence =="
"$PYTHON" -m flow_cpd.cli batches --db "$DB"
"$PYTHON" -m flow_cpd.cli readback \
    --db "$DB" --batch-id "seed${SEED}-${SENSITIVITY}"

echo "done. artifacts written under artifacts/"
