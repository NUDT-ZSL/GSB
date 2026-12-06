#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
mkdir -p samples reports

python3 -m dns_kernel generate \
  --seed 1011 \
  --out samples/sample_seed_1011.json

python3 -m dns_kernel run \
  --input samples/sample_seed_1011.json \
  --db reports/run_seed_1011.sqlite3 \
  --out reports/run_seed_1011.json \
  --fresh >/dev/null

python3 -m dns_kernel reference \
  --input samples/sample_seed_1011.json \
  --out reports/reference_seed_1011.json >/dev/null

python3 -m dns_kernel compare \
  --main reports/run_seed_1011.json \
  --reference reports/reference_seed_1011.json \
  --out reports/compare_seed_1011.json

python3 -m dns_kernel verify \
  --db reports/run_seed_1011.sqlite3 \
  > reports/verify_seed_1011.json

python3 -m dns_kernel status \
  --db reports/run_seed_1011.sqlite3 \
  > reports/status_seed_1011.json

python3 -m unittest discover -s tests -v

