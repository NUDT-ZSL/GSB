#!/usr/bin/env python3
"""可执行入口：按固定种子生成确定性样本输入文件。

用法：
    ./generate_sample.py --seed 20261203 --out data/sample
    python3 generate_sample.py [--seed SEED] [--out DIR]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from robot_kernel.generator import DEFAULT_SEED, generate_scenario  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="按固定种子生成机器人拼装弱网场景的整套输入文件（确定性）。"
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help=f"随机种子，默认 {DEFAULT_SEED}")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "data" / "sample",
                        help="输入文件输出目录，默认 data/sample")
    parser.add_argument("--tick-end", type=int, default=60,
                        help="逻辑时间窗结束 tick，默认 60")
    args = parser.parse_args()

    manifest = generate_scenario(
        seed=args.seed, out_dir=args.out, tick_end=args.tick_end
    )
    print(f"[generate_sample] seed={args.seed} 输出目录={args.out}")
    for name, digest in manifest["files"].items():
        print(f"  {name:<16} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
