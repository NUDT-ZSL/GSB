#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

BENCH_REPEAT="${BENCH_REPEAT:-7}"

bash "$ROOT/scripts/build.sh"
python3 "$ROOT/scripts/run_acceptance.py" --repeat "$BENCH_REPEAT" "$@"
