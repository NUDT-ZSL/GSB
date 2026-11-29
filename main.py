#!/usr/bin/env python3
"""Compatibility alias for ``python run.py``."""

from diveplan.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
