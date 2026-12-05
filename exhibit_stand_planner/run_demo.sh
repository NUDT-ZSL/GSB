#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 main.py demo --project-dir . --seed 20261206
