#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from glaze_selector.generator import generate_demo


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic glaze demo corpus")
    parser.add_argument("--out", default="demo_data")
    parser.add_argument("--recipes", type=int, default=150_000)
    parser.add_argument("--samples", type=int, default=600_000)
    parser.add_argument("--materials", type=int, default=6_000)
    parser.add_argument("--demands", type=int, default=1_200)
    parser.add_argument("--seed", type=int, default=20261212)
    args = parser.parse_args()
    manifest = generate_demo(
        args.out,
        recipes=args.recipes,
        samples=args.samples,
        materials=args.materials,
        demands=args.demands,
        seed=args.seed,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
