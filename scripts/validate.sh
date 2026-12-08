#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SEED="${SEED:-20261209}"
CORPUS="$ROOT/work/corpus"
PROFILES=(
    demo
    empty-frame
    single-frame
    baseline
    alignment
    bitfault
    index-context
    resync
    perf-clean
    perf-malformed
    pressure50
)

echo "[1/6] Building C++17 kernel..."
./scripts/build.sh

echo "[2/6] Running built-in ECC/bitstream/frame self-test..."
./build/gsb_tool selftest
ctest --test-dir build --output-on-failure

echo "[3/6] Running runnable example and deterministic repeat check..."
./build/gsb_example --out "$ROOT/work/example" --seed "$SEED" > "$ROOT/work/example-validate.log"
grep -q "Repeat decode account bytes identical: YES" "$ROOT/work/example-validate.log"
grep -q "pass=YES" "$ROOT/work/example-validate.log"

echo "[4/6] Generating fixed-seed corpus and truth manifest..."
./build/gsb_tool generate --profile suite --out "$CORPUS" --seed "$SEED"

echo "[5/6] Decoding and comparing every profile..."
for profile in "${PROFILES[@]}"; do
    dir="$CORPUS/$profile"
    echo "  - $profile"
    ./build/gsb_tool decode \
        --archive "$dir/archive.gsb" \
        --account "$dir/account.jsonl" \
        --summary "$dir/summary.json" > "$dir/decode.stdout"
    ./build/gsb_tool compare \
        --truth "$dir/truth.json" \
        --account "$dir/account.jsonl" \
        --summary "$dir/summary.json" \
        --report "$dir/report.json" \
        --text "$dir/comparison.txt" > "$dir/compare.stdout"
    grep "^frames=" "$dir/compare.stdout" | tail -1
done

echo "  - repeat decoding resync profile and comparing account bytes..."
resync_dir="$CORPUS/resync"
./build/gsb_tool decode \
    --archive "$resync_dir/archive.gsb" \
    --account "$resync_dir/account.repeat.jsonl" \
    --summary "$resync_dir/summary.repeat.json" > "$resync_dir/decode-repeat.stdout"
cmp "$resync_dir/account.jsonl" "$resync_dir/account.repeat.jsonl"

echo "[6/6] Checking 200 MiB / 25% and 50% / 8-segment resource thresholds..."
./build/gsb_tool perf-check \
    --clean-summary "$CORPUS/perf-clean/summary.json" \
    --malformed-summary "$CORPUS/perf-malformed/summary.json" \
    --pressure-summary "$CORPUS/pressure50/summary.json" \
    --malformed-truth "$CORPUS/perf-malformed/truth.json" \
    --pressure-truth "$CORPUS/pressure50/truth.json" | tee "$CORPUS/perf-check.txt"

echo
echo "VALIDATION PASSED: all exact comparisons, bit offsets, contexts, resync boundaries, determinism, and resource thresholds."
