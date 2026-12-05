#!/usr/bin/env python3
"""根目录便捷入口：运行工作台 CLI（all/run/revise/verify/determinism/serve）。

用法: python run_workbench.py all
      python run_workbench.py serve --port 8765
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))

from dance_workbench.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
