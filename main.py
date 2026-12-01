#!/usr/bin/env python3
"""Alternative root entry point (thin wrapper around ``run_pipeline``)."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from uvkernel.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
