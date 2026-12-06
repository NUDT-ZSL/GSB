#!/usr/bin/env python3
"""土壤空间分析管线可执行入口。

用法：
    ./run_pipeline.py                 # 等价于 all：生成确定性台账 -> 分析 -> 验收
    python3 run_pipeline.py generate  # 仅生成 data/ledger 台账与 data/truth 真值
    python3 run_pipeline.py run      # 读取 data/ledger 运行分析，输出到 output/
    python3 run_pipeline.py accept   # 运行四项验收检查
    python3 run_pipeline.py query S009
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from soil_pipeline.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
