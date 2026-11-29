#!/usr/bin/env python3
"""Convenience entry point for the offline archive-kernel demo."""

import sys

from archive_kernel.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["demo", *sys.argv[1:]]))
