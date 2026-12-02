#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

echo "== environment =="
python3 main.py check-env

echo "== generate deterministic sample =="
python3 main.py generate --seed 20261203 --shard-count 8 --batch-count 14 --out-dir samples/night-seed-20261203

echo "== normal run =="
python3 main.py run --case samples/night-seed-20261203/case.json --output results/normal.json > results/normal.stdout.json
python3 main.py verify --case samples/night-seed-20261203/case.json --result results/normal.json > results/verify-normal.json

echo "== memory boundary matrix =="
python3 main.py boundary --seed 20261203 --output results/boundary-matrix.json > results/boundary.stdout.json

echo "== individual memory boundary runs =="
for boundary in exact minus-one shadow-only; do
  python3 main.py run --case samples/night-seed-20261203/case.json \
    --inject memory-boundary --boundary "$boundary" \
    --output "results/boundary-$boundary.json" > "results/boundary-$boundary.stdout.json"
done

echo "== injected failure rollback =="
python3 main.py run --case samples/night-seed-20261203/case.json --inject load-failure \
  --output results/load-failure.json > results/load-failure.stdout.json
python3 main.py run --case samples/night-seed-20261203/case.json --inject verify-failure \
  --output results/verify-failure.json > results/verify-failure.stdout.json

echo "== injected verify failure with recovery =="
python3 main.py run --case samples/night-seed-20261203/case.json --inject load-failure --recover \
  --output results/load-recover.json > results/load-recover.stdout.json
python3 main.py run --case samples/night-seed-20261203/case.json --inject verify-failure --recover \
  --output results/verify-recover.json > results/verify-recover.stdout.json

echo "== invalid manifest injections (expected exit 2) =="
set +e
python3 main.py run --case samples/night-seed-20261203/case.json --inject cycle \
  --output results/cycle-error.json > results/cycle-error.stdout.json
cycle_code=$?
python3 main.py run --case samples/night-seed-20261203/case.json --inject missing-dependency \
  --output results/missing-error.json > results/missing-error.stdout.json
missing_code=$?
set -e
echo "cycle exit code: $cycle_code; missing-dependency exit code: $missing_code"
test "$cycle_code" -eq 2
test "$missing_code" -eq 2

echo "== byte-for-byte determinism =="
bash scripts/check_determinism.sh

echo "== verify all saved run artifacts =="
python3 scripts/verify_results.py > results/reference-summary.stdout.json

echo "== unit tests =="
python3 -m unittest discover -s tests -v

echo "All run.sh steps completed."
