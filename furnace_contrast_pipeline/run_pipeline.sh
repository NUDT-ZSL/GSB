#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_ROOT="$(cd "${PROJECT_DIR}/.." && pwd)"
CONFIG="${PROJECT_DIR}/configs/default.json"
OUTPUT_DIR="${WORKSPACE_ROOT}/results/run_main"
PYTHON_BIN="${PYTHON_BIN:-python3}"

cd "${PROJECT_DIR}"
PYTHONPATH="${PROJECT_DIR}${PYTHONPATH:+:${PYTHONPATH}}" \
  "${PYTHON_BIN}" -m furnace_contrast.cli run \
    --config "${CONFIG}" \
    --output-dir "${OUTPUT_DIR}" \
    "$@"

ln -sfn "${OUTPUT_DIR}" "${WORKSPACE_ROOT}/results/latest"
echo "结果目录: ${OUTPUT_DIR}"
echo "JSON 结论: ${OUTPUT_DIR}/run_summary.json"
