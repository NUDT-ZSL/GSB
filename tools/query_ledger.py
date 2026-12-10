#!/usr/bin/env python3
"""Query the revision -> affected sheets/regions ledger by batch id.

Usage: python3 tools/query_ledger.py RB-001
       python3 tools/query_ledger.py --list
"""
import json
import sys
from pathlib import Path

LEDGER = Path(__file__).resolve().parent.parent / "reports" / "revision-ledger.json"
REGISTRY = Path(__file__).resolve().parent.parent / "reports" / "run-registry.jsonl"


def main():
    if not LEDGER.exists():
        print("ledger not found; run tools/acceptance.py first", file=sys.stderr)
        return 1
    data = json.loads(LEDGER.read_text(encoding="utf-8"))["batches"]
    if len(sys.argv) < 2 or sys.argv[1] == "--list":
        for b in data:
            print(f"{b['batch_id']}: regions={b['affected_regions']} "
                  f"sheets={len(b['affected_sheets'])} changed={b['changed_points']}")
        return 0
    bid = sys.argv[1]
    match = [b for b in data if b["batch_id"] == bid]
    if not match:
        print(f"batch {bid} not found", file=sys.stderr)
        return 1
    print(json.dumps(match[0], ensure_ascii=False, indent=2))
    if REGISTRY.exists():
        print("\n# run records for this dataset/cut chain:")
        for line in REGISTRY.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec.get("scenario", "").startswith("rev-"):
                print(f"  {rec['ts_utc']} {rec['scenario']} "
                      f"dataset={rec['dataset_version_id']} cut={rec['cut_config_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
