#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python -m pip install \
  --no-index \
  --find-links "${ROOT}/local_wheelhouse" \
  -r "${ROOT}/requirements.txt"

