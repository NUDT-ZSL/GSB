#!/usr/bin/env python3
"""Direct entry point for the orienteering audit kernel.

Run from the repository/workspace root:

    python3 run_audit.py

This regenerates the fixed-seed sample inputs under ``data/``, runs the full
audit, the incremental-vs-full comparison and the constructed-sample
acceptance suite, and writes deterministic artifacts under ``output/``.

Only the Python standard library is used.
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from orient_audit.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
