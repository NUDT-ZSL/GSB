#!/usr/bin/env python3
"""隧道巡检工作流推进内核的可执行入口。

用法示例:
    ./run.py --seed 20261206 --batches 12 --timeout 80
    ./run.py --seed 20261206 --batches 4  --timeout 80 --output reports/run.txt
    ./run.py --verify
    python -m tunnel_kernel --help
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tunnel_kernel.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
