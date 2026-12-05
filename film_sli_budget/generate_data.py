#!/usr/bin/env python3
"""Convenience generator entry: python3 film_sli_budget/generate_data.py."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from film_sli.generator import DEFAULT_SEED, write_generated_files  # noqa: E402


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SEED
    files = write_generated_files(PROJECT_DIR / "data" / "generated", seed)
    for name, path in files.items():
        print(f"{name}: {path}")
