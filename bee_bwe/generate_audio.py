#!/usr/bin/env python3
"""窄带/宽带参考音频生成器入口。

用法::

    python generate_audio.py --seed 20261207 --check
    python generate_audio.py --scenes swarm_pulse --out data/generated

（也兼容 `python generate_audio.py generate ...` 的写法。）
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bee_bwe.cli import main  # noqa: E402


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "generate":
        args = args[1:]
    raise SystemExit(main(["generate", *args]))
