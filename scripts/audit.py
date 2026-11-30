#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from railway_sre.config import load_config, validate_for_startup  # noqa: E402
from railway_sre.db import run_audit  # noqa: E402
from railway_sre.util import atomic_write_json  # noqa: E402


def safe_name(value: str) -> str:
    return "".join(
        character if character.isalnum() or character in "._-" else "_"
        for character in value
    )


def execute_audit(config: object, batch_id: str) -> tuple[dict, Path]:
    report = run_audit(config, batch_id)
    path = config.reports_dir / f"audit_{safe_name(batch_id)}.json"
    atomic_write_json(path, report)
    config.ledger.append(
        "audit_report",
        batch_id=batch_id,
        report_path=str(path),
        total_records=report["total_records"],
        suspected_count=report["suspected_count"],
        production_clean=report["production_clean"],
        report=report,
    )
    return report, path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读扫描生产表并输出压测污染证据")
    parser.add_argument("--root", default=None)
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args(argv)
    config = load_config(args.root)
    validate_for_startup(config)
    report, path = execute_audit(config, args.batch_id)
    config.ledger.sync()
    print(
        json.dumps(
            {
                "ok": True,
                "report_path": str(path),
                "batch_id": report["batch_id"],
                "mode": report["mode"],
                "total_records": report["total_records"],
                "suspected_count": report["suspected_count"],
                "production_clean": report["production_clean"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if report["production_clean"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
