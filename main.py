#!/usr/bin/env python3
"""仓库根目录程序入口。

用法：
  python main.py                 # 直接用 data/ 下默认清单与配置跑完整流水线
  python main.py run -m <清单> -c <配置> -o <输出目录>
  python main.py serve --port 8765
"""

from __future__ import annotations

import sys

from claim_pipeline.cli import DEFAULT_CONFIG, DEFAULT_MANIFEST, main

if __name__ == "__main__":
    if len(sys.argv) == 1:
        argv = ["run", "--manifest", str(DEFAULT_MANIFEST), "--config", str(DEFAULT_CONFIG)]
    else:
        argv = sys.argv[1:]
    raise SystemExit(main(argv))
