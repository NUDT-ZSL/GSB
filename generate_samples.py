#!/usr/bin/env python3
"""Convenience wrapper for the built-in fixed-seed sample generator."""

import sys

from tomato_edit.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
