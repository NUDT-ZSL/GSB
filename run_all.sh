#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

./build.sh
./build/vib_audit selftest
./build/vib_audit run-all --work-dir build/run

echo
echo "===== FINAL VERDICT ====="
cat build/run/FINAL_VERDICT.txt

if grep -q '^OVERALL: PASS$' build/run/FINAL_VERDICT.txt; then
  echo "ACCEPTANCE PASS"
else
  echo "ACCEPTANCE FAIL" >&2
  exit 1
fi
