#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
exec python3 -m pondstore --data-dir "${PONDSTORE_DATA_DIR:-runtime}" "$@"

