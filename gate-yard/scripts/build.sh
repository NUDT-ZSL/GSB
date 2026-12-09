#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

COMPILER="${CC:-}"
if [[ -z "$COMPILER" ]]; then
    for candidate in /usr/bin/gcc gcc-15 /usr/bin/gcc-15 gcc cc; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" --version >/dev/null 2>&1; then
            COMPILER="$candidate"
            break
        fi
    done
fi

if [[ -z "$COMPILER" ]]; then
    echo "No working C compiler found. Install gcc and libc development headers." >&2
    exit 1
fi

echo "Using compiler: $COMPILER"
make -C "$ROOT" CC="$COMPILER" "$@"
