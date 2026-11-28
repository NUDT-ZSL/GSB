#!/usr/bin/env python3
"""Convenience wrapper: python3 demo.py [--port 8000]."""

import sys

from asset_composer.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["serve", *sys.argv[1:]]))
