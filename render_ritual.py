#!/usr/bin/env python3
"""祠堂仪式双耳还原的仓库内命令行入口。

常用流程（在仓库根目录执行）：
    python render_ritual.py generate
    python render_ritual.py validate
    python render_ritual.py render
    python render_ritual.py acceptance
    python render_ritual.py update-material --override data/override_floor.json \
        --prev-out output --out output/run_floor_edit
    python render_ritual.py verify-snapshot --snapshot output/snapshots/snapshot_v1.json
"""

from ritual_binaural.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
