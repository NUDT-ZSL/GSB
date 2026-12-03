#!/usr/bin/env python3
"""Convenience wrapper: generate the seeded synthetic dataset."""

import sys

from contract_review.cli import main


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        args = ["generate", "--out", "data/contract_review"]
    elif args[0] != "generate":
        args = ["generate"] + args
    raise SystemExit(main(args))
