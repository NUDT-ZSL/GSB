#!/usr/bin/env python3
"""工作目录入口：

    python run_pipeline.py generate   # 运行确定性样本生成器，产出 data/water_meters.db 与 output/queries.json
    python run_pipeline.py estimate   # 主估算+对账+选择性重建+快照（默认会重新生成样本）
    python run_pipeline.py audit     # 独立联合选择率核算并逐查询比对
    python run_pipeline.py all        # 生成 + 全流程 + 独立核算

也可使用 `python -m waterstat.cli <command>`。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from waterstat.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
