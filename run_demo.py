#!/usr/bin/env python3
"""运行示例入口：一键生成确定性样本并完成检测、密度统计与真值验收。

用法:
    python run_demo.py                # 默认生成到 data/plankton_demo，产物到 outputs/demo
    python run_demo.py --strict       # 验收门槛未通过时退出码非零
    python run_demo.py --data-dir /tmp/ds --out-dir /tmp/out --seed 42
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from plankton_counter.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
