#!/usr/bin/env bash
# Offline end-to-end driver: data -> gradient check -> stability -> training.
set -euo pipefail

cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"

CONFIGS=(
  "layernorm_gelu"
  "layernorm_sigmoid"
  "rmsnorm_gelu"
  "rmsnorm_sigmoid"
)

echo "==> 1/4 deterministic synthetic dataset"
"$PYTHON" generate_data.py --config default

echo "==> 2/4 elementwise gradient verification (all four combos)"
"$PYTHON" grad_check.py --all-combos

echo "==> 3/4 numerical stability checks (all four combos)"
for cfg in "${CONFIGS[@]}"; do
  "$PYTHON" stability_check.py --config "$cfg"
done

echo "==> 4/4 end-to-end training (all four combos)"
for cfg in "${CONFIGS[@]}"; do
  "$PYTHON" train.py --config "$cfg"
done

echo "All offline checks finished. Reports are under ./artifacts."
