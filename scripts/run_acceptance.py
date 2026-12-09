#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from trial_release.acceptance import run_full_acceptance


if __name__ == "__main__":
    report = run_full_acceptance()
    print(f"VERDICT={report['verdict']} passed={report['passed']}")
    print(f"REPORT={report['evidence_files']['acceptance_markdown']}")
    raise SystemExit(0 if report["passed"] else 1)
