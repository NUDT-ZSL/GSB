#!/usr/bin/env python3
"""Repository-root command line entry for the UVKernel analysis pipeline.

Run from the repository root:

    python3 run_pipeline.py                 # full fixed-seed demo run
    python3 run_pipeline.py -c params.json  # custom parameter dictionary
    python3 run_pipeline.py --help

On business validation errors (missing camera params, frame size mismatch)
the process exits with a non-zero code and writes an ``E_`` prefixed code to
stderr. On success it exits 0 and prints the result directory.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from uvkernel.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
