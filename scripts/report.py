#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.config import DEFAULT_ARTIFACT_ROOT
from plankton_compression.db import ExperimentDB
from plankton_compression.report import generate_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the compression comparison report")
    parser.add_argument("--db-path", default=str(DEFAULT_ARTIFACT_ROOT / "db" / "experiments.db"))
    parser.add_argument("--output", default=str(DEFAULT_ARTIFACT_ROOT / "reports"))
    parser.add_argument("--pipeline-id")
    args = parser.parse_args()
    db = ExperimentDB(args.db_path)
    pipeline_id = args.pipeline_id or db.latest_pipeline_id()
    if pipeline_id is None:
        raise SystemExit("no experiment records found; run the pipeline first")
    report = generate_report(db, args.output, pipeline_id=pipeline_id)
    print(report["markdown_path"])
    print(report["json_path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
