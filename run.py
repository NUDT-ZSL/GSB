#!/usr/bin/env python3
"""GSB 灯光 cue 解析程序仓库入口。

用法（推荐使用项目 .venv 的 Python 3.10）：
    .venv/bin/python run.py demo
    .venv/bin/python run.py generate --seed 20261206
    .venv/bin/python run.py parse
    .venv/bin/python run.py verify
    .venv/bin/python run.py diagnose C12
    .venv/bin/python run.py diagnose --all
    .venv/bin/python run.py reparse

也可：python -m lightcue.cli demo
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lightcue.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
