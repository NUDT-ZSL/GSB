#!/usr/bin/env python3
"""Command-line wrapper for the deterministic sample generator."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ranch_ops.config import DEFAULT_SEED
from ranch_ops.generator import write_workspace


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topology", default="topology.json")
    parser.add_argument("--samples-dir", default="samples")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    result = write_workspace(
        Path(args.topology),
        Path(args.samples_dir),
        seed=args.seed,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
