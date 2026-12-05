#!/usr/bin/env python3
"""Project entry point: ``python3 main.py --help``."""

from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mooring_kernel.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
