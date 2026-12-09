#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONHASHSEED=0
exec python -m diffraction_adjudicator.cli all --regenerate "$@"
