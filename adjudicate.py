#!/usr/bin/env python3
"""Root entry point for the main adjudication program."""

import sys

from haptic_map.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["run", *sys.argv[1:]]))

