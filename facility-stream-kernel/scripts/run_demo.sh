#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

python examples/quickstart.py
printf '\n--- unit tests ---\n'
python -m unittest discover -s tests -v
printf '\n--- full verification ---\n'
python scripts/verify.py
