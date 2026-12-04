#!/usr/bin/env python3
"""Standalone fixed-seed sample generator entry point."""

import sys
from scan_rollout.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
