#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m compileall -q placement_kernel main.py tools tests
python3 -m pytest -q
python3 tools/acceptance.py
