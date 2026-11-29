#!/usr/bin/env python3
"""Standalone fixed-seed sample generator."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ledger_engine.cli import generate_sample_files
from ledger_engine.generator import DEFAULT_SEED
from ledger_engine.model import ValidationError


def main() -> int:
    parser = argparse.ArgumentParser(description="生成巡检与派单固定种子样本")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--input-dir", default="sample_inputs")
    args = parser.parse_args()
    try:
        sample = generate_sample_files(args.seed, Path(args.input_dir))
    except (ValidationError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "input_dir": str(Path(args.input_dir).resolve()),
                "seed": args.seed,
                "counts": sample["sample_manifest"]["counts"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
