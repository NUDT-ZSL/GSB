#!/usr/bin/env python3
"""果园果实成熟度半监督判定系统入口。

常用命令：
    python main.py                # 等价于 all：单次运行 + 对照实验 + 验收自检
    python main.py run            # 仅运行默认配置的完整流程
    python main.py experiment     # 运行种子比例 × 传播轮次对照实验
    python main.py verify         # 运行内嵌真值验收自检
    python main.py query --seed-ratio 0.05 --prop-rounds 60 --round 1
    python main.py list-runs
"""

from orchard_maturity.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
