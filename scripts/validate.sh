#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

python3 -m compileall -q archive_audit archive_verify.py coverage_checker.py
python3 -m unittest discover -s tests -v
python3 scripts/acceptance_check.py
