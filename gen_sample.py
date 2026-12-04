#!/usr/bin/env python3
"""固定种子样本生成入口：python3 gen_sample.py [data_dir]"""
import sys

from organviz.sample import SEED, build_sample

if __name__ == "__main__":
    data_dir = sys.argv[1] if len(sys.argv) > 1 else "data"
    build_sample(data_dir, SEED)
    print(f"样本已生成: {data_dir}/ (seed={SEED})")
