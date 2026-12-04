#!/usr/bin/env python3
"""Convenient local entry point for the GSB aggregation kernel.

Usage: python3 main.py <load|render|migrate|fault|shaping|query> [options]
"""

from gsb_kernel.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
