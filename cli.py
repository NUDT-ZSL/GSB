#!/usr/bin/env python3
"""edgeops 根入口：``python3 cli.py <command>``。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from edgeops.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
