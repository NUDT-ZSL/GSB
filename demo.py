"""便捷演示入口：python demo.py --seed 42 --count 300"""

import sys

from substation_loglab.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main(["demo"] + sys.argv[1:]))
