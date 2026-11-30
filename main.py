#!/usr/bin/env python3
"""命令行入口：python3 main.py <子命令>，无参数时进入交互式工作台。"""

import sys

from petkd.cli import main

if __name__ == "__main__":
    sys.exit(main())
