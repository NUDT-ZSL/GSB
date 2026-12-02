#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
python3 -m buoy_diag.cli demo --root "$ROOT" --frames 36 --db "$ROOT/var/demo.sqlite3"
python3 -m buoy_diag.cli serve --db "$ROOT/var/demo.sqlite3" --host 127.0.0.1 --port 5055
