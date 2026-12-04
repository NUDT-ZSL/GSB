#!/usr/bin/env python3
"""项目入口：python run.py evaluate --input data/input --output reports/report.json"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from luxeval.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
