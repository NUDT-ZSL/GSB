#!/usr/bin/env python3
"""Direct entry point: python3 film_sli_budget/run_pipeline.py."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from film_sli.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
