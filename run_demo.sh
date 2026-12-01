#!/usr/bin/env bash
# Launch the local interactive dental mesh pool workbench.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
exec python3 -m dentalpool.demo "$@"
