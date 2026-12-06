#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.event_generator import DEFAULT_SEED, write_event_stream


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the deterministic logical-time event stream"
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--output",
        default="data/events.json",
        help="output JSON path",
    )
    args = parser.parse_args()
    write_event_stream(args.output, args.seed)
    print(f"wrote {args.output} with seed {args.seed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

