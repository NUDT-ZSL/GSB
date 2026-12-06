#!/usr/bin/env python3
"""林区点云冠层扫描分片预取系统入口。

直接运行: python3 main.py            （等价于 run，执行完整流水线）
常用子命令:
  python3 main.py generate           按固定种子重新生成样本
  python3 main.py run                执行预取/校验/续传/回退/凭证/账目
  python3 main.py verify             凭凭证与账目独立重算校验
  python3 main.py ledger versions    查看账目版本
  python3 main.py ledger show --shard P07
  python3 main.py selftest            运行单元/验收测试
"""

from prefetch.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
