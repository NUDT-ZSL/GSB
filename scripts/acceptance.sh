#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BUILD="${BUILD:-build}"
DATA="$ROOT/data"
OUT="$ROOT/artifacts/acceptance"
mkdir -p "$DATA" "$OUT" "$ROOT/.build-tmp"

export TMPDIR="$ROOT/.build-tmp"
make BUILD_DIR="$BUILD" build

BIN="$ROOT/$BUILD/aerowx-gateway"

echo "[1/5] generating full sparse/dense/corrupt corpora" >&2
"$BIN" generate --data "$DATA/full-sparse.bin" \
  --reference "$DATA/full-sparse.ref" --count 4800 --seed 2026
"$BIN" generate --data "$DATA/full-dense.bin" \
  --reference "$DATA/full-dense.ref" --count 4800 --dense --seed 2027
"$BIN" generate --data "$DATA/corrupt.bin" \
  --reference "$DATA/corrupt.ref" --corrupt --seed 789

echo "[2/5] five-profile field comparison" >&2
"$BIN" compare --input "$DATA/full-sparse.bin" \
  --reference "$DATA/full-sparse.ref" --profile all \
  | tee "$OUT/compare-sparse.jsonl"
"$BIN" compare --input "$DATA/full-dense.bin" \
  --reference "$DATA/full-dense.ref" --profile all \
  | tee "$OUT/compare-dense.jsonl"
"$BIN" compare --input "$DATA/corrupt.bin" \
  --reference "$DATA/corrupt.ref" --profile all \
  | tee "$OUT/compare-corrupt.jsonl"

echo "[3/5] full-batch throughput and tail-latency summaries" >&2
"$BIN" bench --input "$DATA/full-sparse.bin" \
  --reference "$DATA/full-sparse.ref" --profile all --density sparse \
  | tee "$OUT/bench-sparse.jsonl"
"$BIN" bench --input "$DATA/full-dense.bin" \
  --reference "$DATA/full-dense.ref" --profile all --density dense \
  | tee "$OUT/bench-dense.jsonl"

echo "[4/5] 2000/4000 x sparse/dense peak-RSS sequence" >&2
for count in 2000 4000; do
  for density in sparse dense; do
    args=(--data "$DATA/mem-${count}-${density}.bin"
          --reference "$DATA/mem-${count}-${density}.ref"
          --count "$count" --seed "$((count + ${#density}))")
    if [[ "$density" == dense ]]; then
      args+=(--dense)
    fi
    "$BIN" generate "${args[@]}" >/dev/null
  done
done

peak_rss() {
  local file="$1"
  sed -n 's/.*"peak_rss_mib":\([0-9.]*\).*/\1/p' "$file" | tail -1
}

declare -A RSS
for count in 2000 4000; do
  for density in sparse dense; do
    log="$OUT/mem-${count}-${density}.jsonl"
    "$BIN" parse --input "$DATA/mem-${count}-${density}.bin" \
      --profile burst --density "$density" \
      --audit "$DATA/audit-${count}-${density}.jsonl" \
      | tee "$log"
    RSS["${count}-${density}"]="$(peak_rss "$log")"
  done
done

ratio() {
  awk -v a="$1" -v b="$2" 'BEGIN { printf "%.4f", a / b }'
}

sparse_ratio="$(ratio "${RSS[4000-sparse]}" "${RSS[2000-sparse]}")"
dense_ratio="$(ratio "${RSS[4000-dense]}" "${RSS[2000-dense]}")"
both_ratio="$(ratio "${RSS[4000-dense]}" "${RSS[2000-sparse]}")"

printf '{"kind":"memory_growth_check","peak_rss_mib":{"2000-sparse":%s,"4000-sparse":%s,"2000-dense":%s,"4000-dense":%s},"ratios":{"count_sparse":%s,"count_dense":%s,"count_and_density":%s},"limit":1.5,"ok":%s}\n' \
  "${RSS[2000-sparse]}" "${RSS[4000-sparse]}" \
  "${RSS[2000-dense]}" "${RSS[4000-dense]}" \
  "$sparse_ratio" "$dense_ratio" "$both_ratio" \
  "$(awk -v a="$sparse_ratio" -v b="$dense_ratio" -v c="$both_ratio" \
      'BEGIN { print (a <= 1.5 && b <= 1.5 && c <= 1.5) ? "true" : "false" }')" \
  | tee "$OUT/memory-sequence.jsonl"

echo "[5/5] summaries are under $OUT" >&2
