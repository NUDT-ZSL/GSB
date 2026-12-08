#!/usr/bin/env python3
"""One-command entrypoint: generate data/truth, run every scenario, adjudicate.

Usage:
    python3 run_acceptance.py

Exit code 0 means every requirement R1..R8 check passed; otherwise 5 (or a
distinguished business code from data validation).  All evidence is written
under ``reports/`` and generated data under ``data/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adjudicator.orchestrator import run_all  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(run_all())
