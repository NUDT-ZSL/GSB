#!/usr/bin/env bash
# Convenience wrapper: run the audit kernel entry from the script directory.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 run_audit.py "$@"
