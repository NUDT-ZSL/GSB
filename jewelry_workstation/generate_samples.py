#!/usr/bin/env python3
"""固定种子样本生成入口。

用法：
  python3 generate_samples.py --out output/sample_a
  python3 generate_samples.py --out output/sample_a --replay-check   # 连跑两次并逐像素比对
无显示环境也可运行（纯计算，不依赖 Tkinter）。
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jw.generator import GeneratorConfig, generate, save_sample
from jw.utils import ensure_dir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="珠宝多焦面确定性样本生成器")
    parser.add_argument("--out", default="output/sample_a", help="样本输出目录")
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--width", type=int, default=320)
    parser.add_argument("--height", type=int, default=384)
    parser.add_argument("--n-focus", type=int, default=6)
    parser.add_argument("--replay-check", action="store_true", help="重放两次并校验逐像素一致")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    cfg = GeneratorConfig(
        seed=args.seed, width=args.width, height=args.height, n_focus=args.n_focus
    )
    sample = generate(cfg)
    meta = save_sample(sample, args.out)
    print(f"[generate] 已写出 {cfg.n_focus} 焦面样本到 {os.path.abspath(args.out)}")
    print(f"[generate] 暗角真值峰值 true_peak={meta['true_peak']:.4f}")

    if args.replay_check:
        replay = generate(cfg)
        checks = {
            "images": np.array_equal(sample["images"], replay["images"]),
            "gains": np.array_equal(sample["gains"], replay["gains"]),
            "reference": np.array_equal(sample["reference"], replay["reference"]),
            "defocus_masks": np.array_equal(sample["defocus_masks"], replay["defocus_masks"]),
            "depth": np.array_equal(sample["depth"], replay["depth"]),
        }
        ok = all(checks.values())
        for name, passed in checks.items():
            print(f"[replay] {name}: {'逐像素一致' if passed else '不一致！'}")
        if not ok:
            return 2
        ensure_dir(os.path.join(args.out, "replay_check"))
        with open(os.path.join(args.out, "replay_check", "replay_result.txt"), "w", encoding="utf-8") as fh:
            fh.write("ALL_IDENTICAL\n" + "\n".join(f"{k}=True" for k in checks) + "\n")
        print("[replay] 确定性重放校验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
