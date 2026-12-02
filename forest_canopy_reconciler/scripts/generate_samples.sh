#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 -m canopy_kernel.cli generate --output-dir samples --seed 20261203
