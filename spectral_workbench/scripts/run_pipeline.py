#!/usr/bin/env python3
"""运行完整训练-反事实-约束-评分流水线。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from spectra_lab.pipeline import main

if __name__ == "__main__":
    raise SystemExit(main())
