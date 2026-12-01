#!/usr/bin/env bash
# Deterministic local entry point for WSL Ubuntu / generic Linux.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

export PYTHONPATH="${SCRIPT_DIR}/src${PYTHONPATH:+:${PYTHONPATH}}"

CONFIG_PATH="${1:-configs/default.json}"
python3 -m soil_ncv.cli --config "${CONFIG_PATH}" --project-dir "${SCRIPT_DIR}"
