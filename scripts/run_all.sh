#!/usr/bin/env bash
# One-command environment check + deterministic sample generation + pipeline + acceptance.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "== Python =="
python3 --version
python3 -c "import numpy; print('NumPy', numpy.__version__)"

echo "== Generate deterministic sample =="
python3 generate_samples.py

echo "== Run pipeline and acceptance =="
python3 main.py

echo "== Done. Key outputs =="
ls -1 outputs | sed 's/^/  outputs\//'
echo "  snapshots/"
find snapshots -maxdepth 3 -type f | sort | sed 's/^/    /'
