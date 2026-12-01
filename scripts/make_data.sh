#!/usr/bin/env bash
# Regenerate all deterministic local sample inputs (mesh, synthetic cases,
# E_MESH malformed fixtures and the cases catalog).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 tests/make_samples.py
