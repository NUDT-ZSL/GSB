#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PYTHONPATH="$ROOT" python3 main.py all --config config/sample_config.json --output-dir results/latest "$@"
