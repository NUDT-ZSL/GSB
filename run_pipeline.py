#!/usr/bin/env python3
"""项目根目录主脚本：一键完成样本生成、渲染、分析与全部校验。

用法（推荐 Python 3.10 虚拟环境）：
    .venv/bin/python run_pipeline.py
    .venv/bin/python run_pipeline.py --seed 20261206 --out outputs
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from signmath.pipeline import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
