#!/usr/bin/env bash
# Start the road-inspection completion workbench API with uvicorn.
# Usage: ./run.sh [extra uvicorn args...]   e.g. ./run.sh --reload
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$(pwd)${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m uvicorn app.main:app \
  --host "${HOST:-127.0.0.1}" \
  --port "${PORT:-8000}" \
  "$@"
