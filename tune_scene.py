"""Micro-adjust a target and compare local against full re-solve."""

from __future__ import annotations

import sys

from shadow_puppet.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["tune", *sys.argv[1:]]))
