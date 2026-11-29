#!/usr/bin/env python3
"""gsb 命令行入口：python3 main.py <generate|run|verify> ..."""
import sys

from gsb.cli import main

if __name__ == "__main__":
    sys.exit(main())
