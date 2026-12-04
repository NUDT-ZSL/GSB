#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 run.py generate --output-dir data/demo
python3 run.py adjudicate --case-dir data/demo --db data/demo/verdict.db
python3 run.py attribute --case-dir data/demo --db data/demo/verdict.db
