#!/usr/bin/env python3
"""Root entry point: ``python run.py all`` runs the complete local workflow."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from puppet_sync.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
