#!/usr/bin/env python3
"""Run the seeded sample acceptance checks."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sorting_kernel.acceptance import main


if __name__ == "__main__":
    raise SystemExit(main())
