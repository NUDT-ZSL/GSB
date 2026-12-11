#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export TMPDIR="$ROOT/.tmp"
mkdir -p "$TMPDIR"

if [[ -n "${CXX:-}" ]]; then
    COMPILER="$CXX"
elif [[ -x /usr/bin/g++-15 ]]; then
    COMPILER=/usr/bin/g++-15
elif command -v g++ >/dev/null 2>&1 && g++ --version >/dev/null 2>&1; then
    COMPILER=g++
else
    COMPILER=/usr/bin/c++
fi

cmake -S . -B build \
    -DCMAKE_CXX_COMPILER="$COMPILER" \
    -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(getconf _NPROCESSORS_ONLN)"
ctest --test-dir build --output-on-failure

mkdir -p data/generated data/plans data/acceptance
python3 tools/gen_corpus.py --out-dir data/generated
python3 tools/make_chunk_plans.py data/generated/baseline.ink --out-dir data/plans
python3 tools/make_chunk_plans.py data/generated/triple.ink --out-dir data/plans

RUN=data/acceptance
BIN=build/inkernel

for size in baseline triple; do
    "$BIN" analyze "data/generated/$size.ink" --whole \
        --ledger "$RUN/$size-whole.json" --quiet
    "$BIN" analyze "data/generated/$size.ink" --bytewise \
        --ledger "$RUN/$size-bytewise.json" --quiet
    for mode in marker-mid utf8-escape burst; do
        "$BIN" analyze "data/generated/$size.ink" \
            --chunk-plan "data/plans/$size.$mode.plan" \
            --ledger "$RUN/$size-$mode.json" --quiet
    done
    python3 tools/compare_ledger.py \
        "$RUN/$size-whole.json" "$RUN/$size-bytewise.json"
    for mode in marker-mid utf8-escape burst; do
        python3 tools/compare_ledger.py \
            "$RUN/$size-whole.json" "$RUN/$size-$mode.json"
    done
    python3 tools/oracle.py "data/generated/$size.ink" \
        --output "$RUN/$size-oracle.json"
    python3 tools/verify_oracle.py \
        "$RUN/$size-whole.json" "$RUN/$size-oracle.json"
    python3 tools/verify_truth.py \
        "$RUN/$size-whole.json" "data/generated/$size.truth.jsonl"
done

"$BIN" bench data/generated/baseline.ink --chunk-size 16384 \
    >"$RUN/bench-base-16k.txt"
"$BIN" bench data/generated/baseline.ink --chunk-size 65536 \
    >"$RUN/bench-base-64k.txt"
"$BIN" bench data/generated/triple.ink --chunk-size 16384 \
    >"$RUN/bench-triple-16k.txt"
"$BIN" bench data/generated/triple.ink --chunk-size 65536 \
    >"$RUN/bench-triple-64k.txt"

python3 tools/check_bench.py \
    --base16 "$RUN/bench-base-16k.txt" \
    --base64 "$RUN/bench-base-64k.txt" \
    --triple16 "$RUN/bench-triple-16k.txt" \
    --triple64 "$RUN/bench-triple-64k.txt"

echo "ACCEPTANCE_OK"
