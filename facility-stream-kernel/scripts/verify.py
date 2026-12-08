#!/usr/bin/env python3
"""Convenience wrapper: run the full stdlib-only acceptance suite."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from stream_render_kernel.verification import main

if __name__ == "__main__":
    raise SystemExit(main())
