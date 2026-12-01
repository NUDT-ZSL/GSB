#!/usr/bin/env python3
"""根目录便捷入口：生成固定种子样本。

等价于 ``python -m pipe_tracker.generator``，默认输出到 ``data/samples``。
"""

from pipe_tracker.generator import main

if __name__ == "__main__":
    raise SystemExit(main())
