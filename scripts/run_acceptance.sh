#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export CXX="${CXX:-/usr/bin/g++}"

echo "[1/7] building native kernel and baseline"
./scripts/build.sh
make asan

echo "[2/7] rebuilding deterministic local corpus"
python3 tools/build_corpus.py --root . --seed 20261210
python3 tools/build_adaptation_probe.py --root . --seed 20261210

echo "[3/7] verifying all manifests, orders, splits and thread counts"
python3 tools/run_correctness.py

echo "[3b] verifying explicit first-contact adaptation command"
mkdir -p results/adaptation
./build/tilecheck adapt \
  --manifest corpus/manifests/adaptation-probe.jsonl \
  --root . \
  --output results/adaptation/adaptation-probe.jsonl \
  --run-log results/run-observations.jsonl \
  --batch-id adaptation-probe-explicit \
  --jobs 12
python3 tools/compare_accounts.py \
  --kernel results/adaptation/adaptation-probe.jsonl \
  --reference corpus/reference/adaptation-probe.jsonl

echo "[4/7] running AddressSanitizer and UndefinedBehaviorSanitizer"
python3 tools/run_sanitizers.py

echo "[5/7] checking repeated batch duration stability"
python3 tools/check_stability.py --warmup 3 --samples 5 --jobs 12 \
  --output results/benchmark/stability.json

echo "[6/7] benchmarking kernel against sequential baseline"
python3 tools/benchmark.py --runs 21 --warmup 3 --jobs 12 \
  --output results/benchmark/benchmark.json

echo "[7/7] measuring memory bounds and generating report"
python3 tools/memory_check.py --jobs 12 --repeats 5 \
  --output results/benchmark/memory.json
python3 tools/summarize_acceptance.py

echo "ACCEPTANCE PIPELINE COMPLETE"
