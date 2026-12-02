#!/usr/bin/env python3
"""可执行入口：运行预测-回滚内核并输出结构化结果文件与 Markdown 报告。

用法：
    ./run_kernel.py --input data/sample --output results/result.json
    python3 run_kernel.py [--input DIR] [--output FILE.json] [--no-report]
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from robot_kernel.cli import run  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(run())
