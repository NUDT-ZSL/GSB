#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 main.py generate --config config/sample_config.json --output data/generated
python3 main.py run --config config/sample_config.json --input data/generated --output output/run
python3 main.py query-cycle --db output/run/mooring_link_kernel.sqlite3 --link MOOR-C03 --cycle C0078
