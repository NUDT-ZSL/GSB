#!/usr/bin/env python3
"""项目根入口：python run_pipeline.py <command> [options]

等价于 ``python -m loanpack``（需在项目根目录运行）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from loanpack.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
