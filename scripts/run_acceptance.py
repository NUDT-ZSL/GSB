#!/usr/bin/env python3
"""运行端到端验收：python scripts/run_acceptance.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ritual_binaural.acceptance import run_acceptance  # noqa: E402


if __name__ == "__main__":
    report = run_acceptance(root=Path(__file__).resolve().parents[1])
    print(f"\nACCEPTANCE {'ALL_PASS' if report['all_passed'] else 'HAS_FAILURE'} "
          f"({report['passed_count']} passed, {report['failed_count']} failed)")
    print(f"report: {report['report_path']}")
    raise SystemExit(0 if report["all_passed"] else 1)
