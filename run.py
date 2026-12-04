#!/usr/bin/env python3
"""裁决台运行入口：python3 run.py generate --config configs/sample.json"""

import sys

from tunnel_adjudicator.cli import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
