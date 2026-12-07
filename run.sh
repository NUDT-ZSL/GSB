#!/usr/bin/env bash
# cavlab 本地可执行入口：./run.sh [generate|analyze|view|history|readback|verify|all]
set -euo pipefail
cd "$(dirname "$0")"
exec python3 run.py "$@"
