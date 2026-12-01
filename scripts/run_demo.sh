#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

chmod +x run_workbench.sh
./run_workbench.sh run --output output
python3 -m unittest discover -s tests -v
./run_workbench.sh replay output/relation_graph.json --no-write-check
