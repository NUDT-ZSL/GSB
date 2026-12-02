#!/usr/bin/env python3
"""Run the offline kernel acceptance checks and write the JSON report."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from attribution_kernel.acceptance import run_acceptance  # noqa: E402


def main() -> int:
    report = run_acceptance(ROOT / "output" / "acceptance", verbose=True)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
