#!/usr/bin/env python3
"""程序入口：python3 main.py <generate|query|selftest> ..."""

import sys

from uwgesture.cli import main

if __name__ == "__main__":
    sys.exit(main())
