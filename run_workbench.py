from __future__ import annotations

import argparse
import json
from pathlib import Path

from workbench.pipeline import run_workbench
from workbench.synth import DEFAULT_SEED


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic accessibility-classroom compositing and verification workbench"
        )
    )
    parser.add_argument(
        "--out",
        default="artifacts/workbench",
        help="output directory (default: artifacts/workbench)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"sample seed (default: {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="remove the output directory before running",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = run_workbench(Path(args.out), seed=args.seed, fresh=args.fresh)
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if result["summary"]["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
