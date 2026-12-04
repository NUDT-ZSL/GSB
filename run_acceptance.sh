#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 generate_samples.py --outdir samples
python3 tests/acceptance.py
