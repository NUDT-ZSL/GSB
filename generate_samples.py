#!/usr/bin/env python3
from __future__ import annotations

import argparse

from exhibit_pipeline.sample_gen import generate_sample_dataset


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate fixed-seed museum exhibit media samples")
    parser.add_argument("--out", default="data/sample")
    parser.add_argument("--seed", type=int, default=20261130)
    args = parser.parse_args()
    info = generate_sample_dataset(args.out, seed=args.seed)
    for key, value in info.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

