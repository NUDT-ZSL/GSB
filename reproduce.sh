#!/usr/bin/env bash
# Convenience wrapper for fixed-seed two-run byte reproducibility check.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$ROOT/scripts/reproducibility_check.sh" "$@"
