#!/usr/bin/env python3
"""固定种子生成光谱样本 CSV 与曲线 JSON。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from spectra_lab.seed_data import main

if __name__ == "__main__":
    raise SystemExit(main())
