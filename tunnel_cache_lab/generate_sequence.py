#!/usr/bin/env python3
"""Generate the fixed-seed request/response sequence and body fixtures."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cachekernel.generator import generate  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        default=os.path.join(os.path.dirname(__file__), "data"),
    )
    parser.add_argument("--capacity", type=int, default=2300)
    args = parser.parse_args()
    path = generate(args.data_dir, capacity_bytes=args.capacity)
    print("sequence written: %s" % path)


if __name__ == "__main__":
    main()
