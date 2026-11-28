#!/usr/bin/env python3
"""Convenience wrapper: python3 generate_sample.py [--seed N]."""

import sys

from asset_composer.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
