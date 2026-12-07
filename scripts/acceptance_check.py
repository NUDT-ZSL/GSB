#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from molecular_scheduler.acceptance import run_acceptance_check  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(run_acceptance_check())
