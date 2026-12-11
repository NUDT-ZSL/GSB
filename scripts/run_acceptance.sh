#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD="$ROOT/build"
RUN="$ROOT/artifacts/acceptance"
mkdir -p "$RUN"

cmake -S "$ROOT" -B "$BUILD" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build "$BUILD" -j"$(nproc)"
ctest --test-dir "$BUILD" --output-on-failure

"$BUILD/gsb_net" generate --out "$RUN/base" --profile base
"$BUILD/gsb_net" generate --out "$RUN/scale3" --profile 3x
"$BUILD/gsb_net" generate --out "$RUN/mixed" --profile mixed

run_analyze() {
  local corpus="$1"
  local out="$2"
  local batch="$3"
  local shuffle="$4"
  local order="$5"
  local time_file="$6"
  local extra=()
  if [[ "$shuffle" != "-" ]]; then
    extra+=(--shuffle-seed "$shuffle")
  fi
  if [[ "$order" == "edges-first" ]]; then
    extra+=(--edges-first)
  fi
  /usr/bin/time -v "$BUILD/gsb_net" analyze \
    --corpus "$corpus" --out "$out" --batch-size "$batch" \
    --correction-limit 1000000 "${extra[@]}" 2>"$time_file"
}

run_analyze "$RUN/base" "$RUN/base-run" 4096 - normal "$RUN/base-analyze.time"
run_analyze "$RUN/base" "$RUN/base-run-reordered" 1 20261211 edges-first "$RUN/base-reordered.time"
run_analyze "$RUN/scale3" "$RUN/scale3-run" 16384 - normal "$RUN/scale3-analyze.time"
run_analyze "$RUN/scale3" "$RUN/scale3-run-reordered" 1 20261211 edges-first "$RUN/scale3-reordered.time"
run_analyze "$RUN/mixed" "$RUN/mixed-run" 8192 - normal "$RUN/mixed-analyze.time"

python3 "$ROOT/tools/reference_oracle.py" \
  --corpus "$RUN/base" --out "$RUN/base-oracle" --correction-limit 1000000
python3 "$ROOT/tools/reference_oracle.py" \
  --corpus "$RUN/scale3" --out "$RUN/scale3-oracle" --correction-limit 1000000
python3 "$ROOT/tools/reference_oracle.py" \
  --corpus "$RUN/mixed" --out "$RUN/mixed-oracle" --correction-limit 1000000

python3 "$ROOT/tools/compare_outputs.py" \
  --actual "$RUN/base-run" --expected "$RUN/base-oracle" \
  --report "$RUN/base-compare.json"
python3 "$ROOT/tools/compare_outputs.py" \
  --actual "$RUN/scale3-run" --expected "$RUN/scale3-oracle" \
  --report "$RUN/scale3-compare.json"
python3 "$ROOT/tools/compare_outputs.py" \
  --actual "$RUN/mixed-run" --expected "$RUN/mixed-oracle" \
  --report "$RUN/mixed-compare.json"

for profile in base scale3 mixed; do
  "$BUILD/gsb_net" bench \
    --corpus "$RUN/$profile" --calls 300 --warmup 20 \
    --correction-limit 1000000 --out "$RUN/$profile-bench.json"
done

for profile in base scale3; do
  "$BUILD/gsb_net" bench \
    --corpus "$RUN/$profile" --calls 200 --warmup 20 \
    --batch-nonzeros 2000000 --correction-limit 1000000 \
    --out "$RUN/$profile-batched.json"
done

python3 "$ROOT/tools/verify_acceptance.py" \
  --root "$ROOT" --run-root "$RUN" \
  --report "$RUN/acceptance-report.json"
