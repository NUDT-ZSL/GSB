#!/usr/bin/env python3
"""Generate deterministic flood-gate telemetry samples."""

from __future__ import annotations

import argparse

from floodgate.cli import main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        default="all",
        choices=[
            "all",
            "steep_level_blackout",
            "adjacent_flow_reverse",
            "cooling_gap",
        ],
    )
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--out", default="samples")
    parser.add_argument("--compact", action="store_true")
    return parser


def main_cli() -> int:
    args = build_parser().parse_args()
    argv = ["generate", "--scenario", args.scenario, "--out", args.out]
    if args.seed is not None:
        argv.extend(["--seed", str(args.seed)])
    if args.compact:
        argv.append("--compact")
    return main(argv)


if __name__ == "__main__":
    raise SystemExit(main_cli())

