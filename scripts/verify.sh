#!/usr/bin/env bash
# One-command verification: demo pipeline + acceptance tests.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bash "$ROOT/scripts/run_demo.sh"
bash "$ROOT/scripts/run_acceptance.sh"
python3 "$ROOT/scripts/verify_artifacts.py" "$ROOT/out/full" "$ROOT/out/merged"
