#!/usr/bin/env python3
"""共享实验仪器预约高峰准入调度系统 —— 仓库根程序入口。

用法：
    python run.py                 # 用默认种子 20261203 生成样本并跑完整验收
    python run.py --seed 42       # 指定固定整数种子
    python run.py --out outputs    # 指定产物目录
    python run.py query --task T-A03 --at 60   # 回查裁决依据

仅依赖 Python 3 标准库。
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from lab_sched.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
