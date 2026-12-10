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

"${ROOT}/build/gsb_tests"
ctest --test-dir "${ROOT}/build" --output-on-failure

SEED="${SEED:-20261211}"
mkdir -p artifacts/corpus artifacts/acceptance
python3 - <<'PY'
from pathlib import Path

work = Path("artifacts/acceptance-work")
work.mkdir(parents=True, exist_ok=True)
for path in work.glob("*"):
    if path.is_file():
        path.unlink()

corpus = Path("artifacts/corpus")
for path in corpus.glob("faults.*"):
    if path.name not in {"faults.xml", "faults.manifest.json"}:
        path.unlink()
PY

./build/gsb generate \
  --out artifacts/corpus/baseline.xml \
  --audit artifacts/corpus/baseline.manifest.json \
  --scale 1 \
  --seed "${SEED}"

./build/gsb generate \
  --out artifacts/corpus/triple.xml \
  --audit artifacts/corpus/triple.manifest.json \
  --scale 3 \
  --seed "${SEED}"

./build/gsb generate \
  --out artifacts/corpus/faults.xml \
  --audit artifacts/corpus/faults.manifest.json \
  --scale 1 \
  --seed "${SEED}" \
  --faults \
  --minimum-bytes 400000 \
  --minimum-documents 120 \
  --minimum-elements 2000

python3 tools/verify_acceptance.py \
  --root "${ROOT}" \
  --binary "${ROOT}/build/gsb" \
  --baseline "${ROOT}/artifacts/corpus/baseline.xml" \
  --triple "${ROOT}/artifacts/corpus/triple.xml" \
  --faults "${ROOT}/artifacts/corpus/faults.xml" \
  --work "${ROOT}/artifacts/acceptance-work" \
  --report "${ROOT}/artifacts/acceptance/acceptance_report.json"
