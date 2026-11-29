from __future__ import annotations

import argparse
import json
from pathlib import Path

from dispatch_analytics.pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalize, estimate joins, aggregate, incrementally merge and verify dispatch metrics."
    )
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--reports", type=Path, default=Path("reports"))
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=Path("artifacts/snapshot.json"),
    )
    parser.add_argument("--versions", nargs="+", default=["v1", "v2"])
    parser.add_argument("--reset", action="store_true", help="Ignore any persisted snapshot.")
    args = parser.parse_args()
    results = run_pipeline(
        data_root=args.data,
        report_root=args.reports,
        snapshot_path=args.snapshot,
        versions=args.versions,
        reset=args.reset,
    )
    print(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
