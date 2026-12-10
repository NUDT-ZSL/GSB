#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# Prefer the working system compiler when the PATH g++ wrapper is stale.
if ! g++ --version >/dev/null 2>&1 && [ -x /usr/bin/g++ ]; then
  export CXX=/usr/bin/g++
fi
make "$@"
