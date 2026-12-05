#!/usr/bin/env python3
"""样本生成入口：按固定种子在本地生成确定性手语教学样本。

示例：
    .venv/bin/python scripts/generate_samples.py
    .venv/bin/python scripts/generate_samples.py --seed 42 --out /tmp/sample
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from signmath.config import DEFAULT_SEED  # noqa: E402
from signmath.samples import generate_sample, write_sample  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成确定性手语数学教学样本")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子")
    parser.add_argument(
        "--out",
        default=str(REPO_ROOT / "outputs" / "sample"),
        help="样本输出目录（frames.npy / truth.json / 轨迹 / manifest）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    sample = generate_sample(seed=args.seed)
    hashes = write_sample(sample, args.out)
    print(f"已生成样本: {Path(args.out).resolve()}")
    print(f"  seed={args.seed} frames={sample.frames.shape} dtype={sample.frames.dtype}")
    print(f"  segments={len(sample.segments)} events={len(sample.events)} "
          f"head={sample.head.shape} subtitle={sample.subtitle.shape}")
    for name, digest in hashes.items():
        print(f"  sha256 {name}: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
