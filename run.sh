#!/usr/bin/env bash
# Convenience wrapper for the full deterministic demo.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$ROOT/scripts/run_demo.sh" "$@"
