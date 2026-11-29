#!/usr/bin/env python3
"""Generate the fixed-seed sample input project."""

from __future__ import annotations

import argparse
from typing import Optional

from hotel_autoscaler.engine import validate_project
from hotel_autoscaler.report import write_json
from hotel_autoscaler.sample import DEFAULT_SEED, generate_project


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the hotel autoscaling sample project.")
    parser.add_argument(
        "--output",
        default="samples/sample_project.json",
        help="output JSON path",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"sample seed (default: {DEFAULT_SEED})",
    )
    parser.add_argument("--compact", action="store_true", help="use compact JSON")
    args = parser.parse_args(argv)
    project = generate_project(args.seed)
    validate_project(project)
    write_json(args.output, project, compact=args.compact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
