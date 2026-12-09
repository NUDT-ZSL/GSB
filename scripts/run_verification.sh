#!/usr/bin/env bash
# Canonical one-click acceptance for the GSB profile ledger kernel.
#
# Steps:
#   1. locate the Rust toolchain and build the release binary + run tests
#   2. run the full corpus x split-scheme matrix against the independent
#      Python whole-block reference (consistency + perf + latency + memory)
#   3. run randomized arbitrary-cut fuzzing
#
# Produces reports/acceptance/acceptance-report.json (and .md),
# reports/acceptance/diff-list.json, metrics-summary.json and
# reports/acceptance/fuzz-report.json.  Exits non-zero on any failure.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! command -v cargo >/dev/null 2>&1; then
  for candidate in \
    /home/liang/.feedback/runtime-home/*/.rustup/toolchains/stable-*/bin \
    /home/liang/.cargo/bin \
    /usr/local/cargo/bin \
    /root/.cargo/bin; do
    if [ -x "$candidate/cargo" ]; then
      export PATH="$candidate:$PATH"
      break
    fi
  done
fi

PYTHON="${PYTHON:-python3}"

echo "== toolchain =="
cargo --version
rustc --version
"$PYTHON" --version

echo "== cargo test (library + integration unit tests) =="
cargo test --release

echo "== cargo build --release =="
cargo build --release

MATRIX_ARGS=()
if [ "${QUICK:-0}" = "1" ]; then
  MATRIX_ARGS+=(--quick)
fi

echo "== acceptance matrix (corpora x schemes vs whole-block reference) =="
mkdir -p "$ROOT/target/verify-work" "$ROOT/target/fuzz-work"
"$PYTHON" tools/verify_matrix.py --root "$ROOT" --work-dir "$ROOT/target/verify-work" "${MATRIX_ARGS[@]}"

echo "== randomized split fuzz =="
"$PYTHON" tools/fuzz_splits.py --root "$ROOT" --work-dir "$ROOT/target/fuzz-work" --cases "${FUZZ_CASES:-60}"

echo "== verification complete =="
"$PYTHON" - <<'PY'
import json, pathlib
root = pathlib.Path(".")
r = json.loads((root/"reports/acceptance/acceptance-report.json").read_text())
f = json.loads((root/"reports/acceptance/fuzz-report.json").read_text())
print(f"matrix all_passed={r['all_passed']} checks={len(r['checks'])} diffs={r['totals']['diff_count']}")
print(f"fuzz all_passed={f['all_passed']} cases={f['cases']} runs={f['runs']} diffs={f['diff_count']}")
if not r["all_passed"] or not f["all_passed"]:
    raise SystemExit(1)
PY
