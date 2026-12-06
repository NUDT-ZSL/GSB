#!/usr/bin/env python3
"""仓库根运行入口：python run.py <command>。命令说明见 RUNBOOK.md。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from radio_adjudicator.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
