#!/usr/bin/env python3
"""Compatibility entry point; equivalent to ``python parkphoto.py``."""

from parkphoto.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
