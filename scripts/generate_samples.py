#!/usr/bin/env python3
"""Generate the fixed-seed donation preflight sample bundle."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from donation_preflight.constants import DEFAULT_SEED
from donation_preflight.generator import write_sample_bundle


def main() -> int:
    parser = argparse.ArgumentParser(
        description="生成固定种子的公益捐赠压缩编码协商样本"
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "data",
        help="输出目录，默认 data/",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"固定随机种子，默认 {DEFAULT_SEED}",
    )
    args = parser.parse_args()
    manifest = write_sample_bundle(args.out_dir, seed=args.seed)
    print(f"样本已生成: {args.out_dir}")
    print(f"seed={manifest['seed']} requests={manifest['counts']['requests']}")
    print(f"samples.json sha256={manifest['sample_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
