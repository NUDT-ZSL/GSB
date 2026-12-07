#!/usr/bin/env python3
"""变更窗口裁决内核统一入口。

常用命令（在本目录下）：
    python3 run.py generate           # 生成固定种子样本与人工标注基准
    python3 run.py demo               # 一键端到端验收
    python3 run.py adjudicate         # 裁决 samples/seed_window
    python3 run.py verify-baseline    # 核对人工标注基准
    python3 run.py incremental-demo   # 新增/撤销增量一致性演练
    python3 run.py query --window WIN-SEED-20261215 --change CHG-TRD-CFG-01
    python3 run.py serve              # 本地 HTTP 回读服务
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orchestrator.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
