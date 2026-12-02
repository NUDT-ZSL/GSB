#!/usr/bin/env bash
# Executable entry point for the robot motion-blur kernel.
# Usage: ./run.sh setup | generate | validate | run | verify | incremental | inject | all | test
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="${PYTHON:-$SCRIPT_DIR/.venv/bin/python}"
else
  PYTHON_BIN="${PYTHON:-python3}"
fi

if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
  echo "numpy is required. Install it with: $PYTHON_BIN -m pip install -r requirements.txt" >&2
  exit 3
fi

case "${1:-all}" in
  setup)
    "$PYTHON_BIN" -m pip install -r requirements.txt
    ;;
  generate)
    shift; exec "$PYTHON_BIN" -m robotblur.cli generate "$@"
    ;;
  validate)
    shift; exec "$PYTHON_BIN" -m robotblur.cli validate "$@"
    ;;
  run)
    shift; exec "$PYTHON_BIN" -m robotblur.cli run "$@"
    ;;
  verify)
    shift; exec "$PYTHON_BIN" -m robotblur.cli verify "$@"
    ;;
  incremental)
    shift; exec "$PYTHON_BIN" -m robotblur.cli incremental "$@"
    ;;
  inject)
    shift; exec "$PYTHON_BIN" -m robotblur.cli inject "$@"
    ;;
  test)
    shift; exec "$PYTHON_BIN" -m pytest tests "$@"
    ;;
  all)
    shift || true
    exec "$PYTHON_BIN" -m robotblur.cli all "$@"
    ;;
  *)
    echo "unknown subcommand: $1 (expected setup|generate|validate|run|verify|incremental|inject|all|test)" >&2
    exit 2
    ;;
esac
