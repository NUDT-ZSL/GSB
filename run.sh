#!/usr/bin/env bash
# Convenience wrapper: run the UVKernel pipeline from the repository root.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 run_pipeline.py "$@"
