#!/usr/bin/env python3
"""Run the adjudication kernel on a local event stream and scaling declaration."""

from __future__ import annotations

import argparse
from pathlib import Path

from floodgate.runner import adjudicate_files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", required=True)
    parser.add_argument("--scaling", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--ledger",
        default=None,
        help="审计账本路径；省略时使用 <out>/ledger.jsonl",
    )
    args = parser.parse_args()
    result = adjudicate_files(
        events_path=args.events,
        scaling_path=args.scaling,
        ledger_path=args.ledger or str(Path(args.out) / "ledger.jsonl"),
        out_dir=args.out,
    )
    print(
        f"run_id={result['run_id']} "
        f"decisions={len(result['report']['decisions'])} "
        f"ledger_appended={result['ledger_summary']['appended_entries']} "
        f"out={result['out_dir']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

