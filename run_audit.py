#!/usr/bin/env python3
"""Root wrapper for the acoustic graph audit pipeline.

Usage:
    .venv/bin/python run_audit.py            # full generate + audit
    .venv/bin/python run_audit.py generate   # only (re)generate sample graphs
    .venv/bin/python run_audit.py --out /tmp/audit_out
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from acoustic_audit.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
