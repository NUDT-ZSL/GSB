#!/usr/bin/env python3
"""Repository entry point for the parcel scan kernel.

Examples:
    python3 run.py run
    python3 run.py query --barcode PKG-1001 --json
    python3 run.py verify
    python3 tests/acceptance.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kernel.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
