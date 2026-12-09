#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -z "${CXX:-}" ]]; then
    if [[ -x /usr/bin/g++ ]]; then
        export CXX=/usr/bin/g++
    elif command -v g++ >/dev/null 2>&1; then
        export CXX=g++
    elif command -v clang++ >/dev/null 2>&1; then
        export CXX=clang++
    else
        echo "No C++ compiler found" >&2
        exit 1
    fi
fi

make all CXX="$CXX" "$@"
