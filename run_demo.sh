#!/usr/bin/env bash
set -euo pipefail

python3 -m heritage_inspect \
  --sample-dir samples/batch_demo \
  --trigger-version 2026.1 \
  --component-version 2025.1 \
  --terms-version 2026.1 \
  --compare-trigger-version 2025.1 \
  --compare-component-version 2026.1 \
  --output-dir out/demo

python3 -m unittest discover -s tests
