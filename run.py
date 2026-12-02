#!/usr/bin/env python3
"""Convenience entry point: ``python run.py all`` runs the whole project."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from seaweed_chain.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
