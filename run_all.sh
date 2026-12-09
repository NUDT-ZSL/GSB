#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

export CXX="${CXX:-/usr/bin/g++}"

bash "$ROOT/scripts/build.sh"
python3 "$ROOT/tools/run_acceptance.py" "$@"
