#!/usr/bin/env python3
"""园林植被可见性预演系统的可重复运行入口。

依次执行：固定种子场景生成（含独立解析参考）→ 视锥粗剔除 → 深度金字塔
层级遮挡 → 树种/材质批次 → 差异清单 → 俯视地图与图库 → 快照 →
粗糙基线对照 → 增量重算等价核对 → 验收断言。

用法：
    python3 run_pipeline.py                 # 全量三剖面 + 全部验收
    python3 run_pipeline.py --quick         # 冒烟（garden + nearfield，低采样）
    python3 run_pipeline.py --profiles garden,nearfield
    python3 -m gardenvis.cli generate --profile all
    python3 -m gardenvis.cli view --snapshot output/snapshots/runs/.../...
"""
from __future__ import annotations

import sys

from gardenvis.cli import main

if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in {
        "generate", "run", "verify", "view", "compare", "-h", "--help",
    }:
        argv = ["run", *argv]
    sys.exit(main(argv))
