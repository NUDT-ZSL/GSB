#!/usr/bin/env python3
"""Compatibility entry point for ``python3 main.py``."""

from seedbed_kernel.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
