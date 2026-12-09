#!/usr/bin/env python3
"""Convenience entry point.

Examples:
    python3 run_estimate.py estimate --input data/layered_ledger.csv.gz
    python3 run_estimate.py estimate --input ledger.xlsx --target-quarter 2026Q1
"""

from groundwater_audit.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
