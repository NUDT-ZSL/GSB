#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

set +e
python3 -m h3_resume.cli validate \
  --input tests/fixtures/invalid_bundle \
  --format json
RC=$?
set -e

echo "装载器退出码: $RC（预期 2）"
test "$RC" -eq 2
echo "LOADER_ERROR_DEMO_PASS"
