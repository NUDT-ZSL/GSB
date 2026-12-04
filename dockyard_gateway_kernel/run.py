#!/usr/bin/env python3
"""项目根入口：python run.py --seed ... --events ... --max-connections ... ..."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gw_kernel.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
