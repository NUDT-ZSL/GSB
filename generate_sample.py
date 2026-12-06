#!/usr/bin/env python3
"""固定整数种子样本生成入口（仅标准库）。

用法:
    python3 generate_sample.py --seed 20261206 --out samples/seed_20261206
    python3 generate_sample.py --seed 1 --out samples/seed_1

也可使用包入口: python3 -m prosthetic_train.cli generate --seed 20261206 --out ...
"""

import sys

from prosthetic_train.cli import main

if __name__ == "__main__":
    sys.exit(main(["generate", *sys.argv[1:]]))
