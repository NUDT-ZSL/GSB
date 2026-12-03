#!/usr/bin/env python3
"""Compatibility launcher for the fixed-seed sample generator."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from facepipe.generator import main


if __name__ == "__main__":
    raise SystemExit(main())
