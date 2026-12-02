#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
python3 -m buoy_diag.cli serve --db "${BUOY_DB:-$ROOT/var/demo.sqlite3}" --host 127.0.0.1 --port "${PORT:-5055}"
