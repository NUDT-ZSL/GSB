#!/usr/bin/env python3
"""重建分析入口脚本（校验 / 运行 / 回看 / 比较 / 验收 / 自检）。

常用命令::

    python run_analysis.py inspect data/generated/bee_seed20261207/manifest.json
    python run_analysis.py run data/generated/bee_seed20261207/manifest.json \\
        --batch-id b01_default
    python run_analysis.py show --batch-id b01_default
    python run_analysis.py acceptance data/generated/bee_seed20261207/manifest.json \\
        --batch-id b01_default
    python run_analysis.py compare --batch-a b01_default --batch-b b02_sharp \\
        --recording swarm_pulse
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bee_bwe.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
