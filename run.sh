#!/usr/bin/env bash
# Executable entry point for the SmokeEgress kernel.
# Usage: ./run.sh [generate|validate|run|verify|all|test] [extra args...]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON:-python3}"

if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
    echo "numpy is required. Install it with: $PYTHON_BIN -m pip install -r requirements.txt" >&2
    exit 3
fi

COMMAND="${1:-all}"
shift || true

case "$COMMAND" in
    generate) exec "$PYTHON_BIN" -m smoke_egress.cli generate --scene-dir scene "$@" ;;
    validate) exec "$PYTHON_BIN" -m smoke_egress.cli validate --scene-dir scene "$@" ;;
    run)      exec "$PYTHON_BIN" -m smoke_egress.cli run --scene-dir scene --out outputs/run1 "$@" ;;
    verify)   exec "$PYTHON_BIN" -m smoke_egress.cli verify --scene-dir scene --run-dir outputs/run1 "$@" ;;
    test)     exec bash scripts/run_tests.sh ;;
    all)
        "$PYTHON_BIN" -m smoke_egress.cli all --scene-dir scene --out outputs/run1 "$@"
        ;;
    *)
        exec "$PYTHON_BIN" -m smoke_egress.cli "$COMMAND" "$@"
        ;;
esac
