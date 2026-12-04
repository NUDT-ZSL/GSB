#!/usr/bin/env python3
"""兼容入口：``python main.py <command>`` 等价于 ``python render_ritual.py <command>``。"""

from ritual_binaural.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
