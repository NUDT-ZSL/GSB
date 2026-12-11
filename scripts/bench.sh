#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
BUILD="${BUILD:-build}"
if [[ ! -x "$BUILD/birdsum" ]]; then
  make all BUILD="$BUILD"
fi
make data BUILD="$BUILD" >/dev/null
mkdir -p "$BUILD/bench"

run_one() {
  local name="$1"
  local corpus="$2"
  local sites="$3"
  local out="$BUILD/bench/$name"
  rm -rf "$out"
  local time_file="$BUILD/bench/$name.time"
  /usr/bin/time -v -o "$time_file" \
    "$BUILD/birdsum" analyze --input "$corpus" --sites "$sites" --out "$out" \
    >/dev/null
  awk -v n="$name" '
    /Elapsed \(wall clock\) time/ {gsub(/.*: /,""); t=$0}
    /Maximum resident set size/ {r=$NF}
    END {printf "%s\ttime=%s\trss_kib=%s\n", n, t, r}
  ' "$time_file"
}

run_one base "$BUILD/data/corpus_base.tsv" "$BUILD/data/sites_base.tsv"
run_one scale3x "$BUILD/data/corpus_3x.tsv" "$BUILD/data/sites_3x.tsv"
