#!/usr/bin/env python3
"""Convenience entry point: ``python3 demo.py --hierarchy data/...``.

The canonical module entry is ``python3 -m anatomy_kernel.cli``; this wrapper
only makes the package importable when the script is invoked by path.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from anatomy_kernel.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
