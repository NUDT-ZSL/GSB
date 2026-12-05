#!/usr/bin/env python3
"""海洋观测网络夜间训练协调系统入口。

用法：
    python3 main.py generate            # 生成确定性场景与事件流
    python3 main.py run                 # 全量运行并产出账目/报告/数据库
    python3 main.py run --stop-after 5  # 处理 5 轮后模拟中断
    python3 main.py run --resume        # 从 SQLite 快照续算剩余轮次
    python3 main.py verify              # 独立核算与浮标纳入统计
    python3 main.py selftest            # 验收自检（含构造样本与续算一致性）
"""

from ocean_fl.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
