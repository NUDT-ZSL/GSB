#!/usr/bin/env python3
"""Executable repository entry point for bridge health monitoring analysis."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bridge_hm.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
