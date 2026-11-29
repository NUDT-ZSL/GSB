#!/usr/bin/env python3
"""Run the deterministic parade experience demo."""

import sys

from parade_engine.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["demo", *sys.argv[1:]]))
