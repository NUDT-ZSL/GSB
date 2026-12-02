"""Solve and lamp-screen contour check entry point."""

from __future__ import annotations

import sys

from shadow_puppet.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["solve", *sys.argv[1:]]))
