#!/usr/bin/env python3
"""根目录便捷入口：按固定种子生成三机位排练素材。

用法: python generate_data.py [--config configs/rehearsal.json] [--out data/rehearsal] [--seed 20261206]
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))

from dance_workbench.generate import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
