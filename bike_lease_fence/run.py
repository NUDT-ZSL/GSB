#!/usr/bin/env python3
"""项目本地运行入口。

用法：
    python3 run.py run                 # 固定种子生成样本并执行完整流水线
    python3 run.py run --seed 42
    python3 run.py replay --stream data/stream.json
    python3 run.py query --site S02 --section rejected
    python3 run.py generate --out data/stream.json --seed 20261202
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bike_fence.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
