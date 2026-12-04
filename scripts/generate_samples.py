#!/usr/bin/env python3
"""Generate repository-local deterministic sample streams."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from solar_aggregator.generation import generate_all
from solar_aggregator.scenarios import scenario_names


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(REPO_ROOT / "data" / "scenarios"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--scenario",
        action="append",
        choices=scenario_names(),
        help="repeatable; default=all",
    )
    args = parser.parse_args()
    names = tuple(args.scenario) if args.scenario else scenario_names()
    results = generate_all(args.out, force=args.force, names=names)
    for result in results:
        print(
            f"{result['scenario']}: {result.get('valid_event_lines', '-')} valid, "
            f"{result.get('invalid_event_lines', '-')} invalid -> {result['directory']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

