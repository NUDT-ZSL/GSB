#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOCKET="${1:-$ROOT/run/canonical-control.sock}"

if [[ ! -S "$SOCKET" ]]; then
    echo "Control socket not found: $SOCKET" >&2
    exit 2
fi

echo "Applying online hotfix through $SOCKET"
python3 "$ROOT/scripts/gatectl.py" "$SOCKET" REPAIR
python3 "$ROOT/scripts/gatectl.py" "$SOCKET" STATUS
