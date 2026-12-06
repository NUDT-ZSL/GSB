#!/usr/bin/env python3
"""Repository-root launcher: python3 mortise_archive.py process data/records"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mortise_tenon.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
