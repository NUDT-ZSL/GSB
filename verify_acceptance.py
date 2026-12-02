#!/usr/bin/env python3
"""验收入口：运行完整流水线并执行全部验收断言，失败时以非零码退出。

对应任务“验收”条款：
- 以解析参考可见清单核对各视角剔除差异与位置；
- 用近景遮挡样本核对层级遮挡查询；
- 改视角/遮挡体后增量重算与全量结果完全一致；
- 快照遮挡版本变化被视图应用拒绝。

也可直接运行单元测试：``python3 -m unittest discover -s tests -v``。
"""
from __future__ import annotations

import sys

from gardenvis.cli import main

if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("run", "verify"):
        argv = ["run", *argv]
    sys.exit(main(argv))
