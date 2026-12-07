#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_pipeline.config import load_config  # noqa: E402
from sorting_pipeline.io_utils import read_json  # noqa: E402
from sorting_pipeline.ledger import query_ledger  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Review persisted component decisions")
    parser.add_argument("--config", default=str(ROOT / "config" / "pipeline.json"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--component-id", default=None)
    parser.add_argument("--batch", default=None)
    parser.add_argument("--only-rejected", action="store_true")
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args()

    if not args.component_id and not args.batch:
        parser.error("At least one of --component-id or --batch is required")
    config = load_config(args.config)
    output_dir = Path(args.output_dir) if args.output_dir else ROOT / config["output_dir"]
    if not output_dir.is_absolute():
        output_dir = ROOT / output_dir
    ledger_path = output_dir / "ledger.jsonl"
    if not ledger_path.exists():
        raise FileNotFoundError(f"Ledger not found: {ledger_path}")
    records = query_ledger(
        ledger_path,
        component_id=args.component_id,
        batch_id=args.batch,
        only_rejected=args.only_rejected,
    )
    if not records:
        raise SystemExit("No matching ledger records")
    payload: object = records
    if args.component_id and len(records) == 1:
        payload = records[0]
    if args.pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
