#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

CXX_COMPILER="${CXX:-/usr/bin/g++}"
if [ ! -x "${CXX_COMPILER}" ]; then
  CXX_COMPILER="$(command -v g++)"
fi

cmake -S "${ROOT}" -B "${ROOT}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER="${CXX_COMPILER}"
cmake --build "${ROOT}/build" --parallel "$(nproc)"

./build/pollinator_tests
ctest --test-dir build --output-on-failure

SEED="${SEED:-20261211}"
./build/pollinator generate --out artifacts/corpus/baseline --seed "${SEED}" --scale 1
./build/pollinator generate --out artifacts/corpus/triple --seed "${SEED}" --scale 3

python3 tools/reference_oracle.py \
  --ledger artifacts/corpus/baseline/ledger.txt \
  --out artifacts/baseline-reference.json
python3 tools/reference_oracle.py \
  --ledger artifacts/corpus/triple/ledger.txt \
  --out artifacts/triple-reference.json

./build/pollinator analyze \
  --ledger artifacts/corpus/baseline/ledger.txt \
  --out artifacts/baseline-report.json
./build/pollinator analyze \
  --ledger artifacts/corpus/triple/ledger.txt \
  --out artifacts/triple-report.json

./build/pollinator bench \
  --ledger artifacts/corpus/baseline/ledger.txt \
  --repeat 20 \
  --out artifacts/baseline-bench.json
./build/pollinator bench \
  --ledger artifacts/corpus/triple/ledger.txt \
  --repeat 10 \
  --out artifacts/triple-bench.json

python3 tools/verify_acceptance.py \
  --root "${ROOT}" \
  --binary build/pollinator \
  --baseline-ledger artifacts/corpus/baseline/ledger.txt \
  --baseline-report artifacts/baseline-report.json \
  --baseline-reference artifacts/baseline-reference.json \
  --triple-ledger artifacts/corpus/triple/ledger.txt \
  --triple-report artifacts/triple-report.json \
  --triple-reference artifacts/triple-reference.json \
  --verification-out artifacts/acceptance-report.json
