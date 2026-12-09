#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

./build.sh
python3 tests/test_contract.py
python3 tools/acceptance.py
