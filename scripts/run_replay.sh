#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SEED="${SEED:-20261209}"
CALLS="${CALLS:-100000}"
ITERATIONS="${ITERATIONS:-5}"
PAIR_ITERATIONS="${PAIR_ITERATIONS:-7}"
SCALES="${SCALES:-min small medium bench max}"
SCHEMES="${SCHEMES:-byte half_tag utf8_mid burst regular}"

bash scripts/setup_env.sh

mkdir -p generated reports/results reports/metrics

echo "==> Generating fixed-seed streams and split plans (seed=$SEED)"
./build/fk-generate --root generated --seed "$SEED"

echo "==> Building independent whole-segment references"
for scale in $SCALES; do
  python3 tools/reference.py \
    --stream "generated/datasets/${scale}.bin" \
    --out "generated/references/${scale}.reference.json"
done

echo "==> Running unit tests"
ctest --test-dir build --output-on-failure

echo "==> Replaying every scale/scheme configuration"
for scale in $SCALES; do
  for scheme in $SCHEMES; do
    ./build/fk-replay \
      --scale "$scale" \
      --scheme "$scheme" \
      --seed "$SEED" \
      --iterations "$ITERATIONS"
  done
done

echo "==> Recording same-input byte/regular throughput pair"
./build/fk-replay --pair \
  --scale bench \
  --seed "$SEED" \
  --iterations "$PAIR_ITERATIONS"

echo "==> Running POSIX-thread native driver (>=50000 calls)"
./build/fk-thread-stress \
  --payload generated/crosstalk/a.bin \
  --calls 50000 \
  --threads 4 \
  --out reports/thread_stress.json

echo "==> Running external ctypes high-frequency and order-swap checks"
python3 tools/external_calls.py --calls "$CALLS"

echo "==> Verifying consistency, gates and writing reports"
python3 tools/verify.py

echo "Replay complete. See reports/REPORT.md and reports/replay_report.json"
