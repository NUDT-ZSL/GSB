#!/usr/bin/env python3
"""Run independent acceptance recomputation against generated inputs/outputs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aquafarm.acceptance import run_acceptance


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse and recompute acceptance invariants")
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--db-path", default=None)
    args = parser.parse_args()

    errors = run_acceptance(args.input_dir, args.output_dir, args.db_path)
    if errors:
        print("ACCEPTANCE FAILED")
        for error in errors:
            print(f"- {error}")
        return 1
    print("ACCEPTANCE PASSED: assignment truth, late replay, window revisions, gaps, reconciliation and SQLite counts verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
