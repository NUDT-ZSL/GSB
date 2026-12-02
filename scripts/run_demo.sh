#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="${PYTHON:-python3}"

$PYTHON -m cascade_shadow_demo generate-scene --seed 20261203 --out outputs/scene_input
$PYTHON -m cascade_shadow_demo run --config configs/default.json --scene-input outputs/scene_input
$PYTHON -m cascade_shadow_demo verify-incremental --seed 20261203 --workdir outputs/verification
$PYTHON -m cascade_shadow_demo verify-snapshots --seed 20261203 --workdir outputs/snapshot_check
$PYTHON -m unittest discover -s tests -v

echo "Demo outputs are under outputs/ and snapshots/."
