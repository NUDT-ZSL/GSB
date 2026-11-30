#!/usr/bin/env python3
"""Convenience entry point for the screenshot recovery CLI."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui_recovery.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
