from __future__ import annotations

import os
from typing import Any, Dict

from .common import write_json_atomic
from .diagnostics import render_diagnostic_markdown
from .engine import pipeline_summary


def write_bundle_reports(output_dir: str, bundle: Dict[str, Any]) -> Dict[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    paths = {
        "lineage": os.path.join(output_dir, "lineage_report.json"),
        "notifications": os.path.join(output_dir, "notification_report.json"),
        "tombstones": os.path.join(output_dir, "tombstone_report.json"),
        "reconciliation": os.path.join(output_dir, "reconciliation_report.json"),
        "diagnostic_json": os.path.join(output_dir, "diagnostic_report.json"),
        "diagnostic_markdown": os.path.join(output_dir, "diagnostic_view.md"),
        "verification": os.path.join(output_dir, "verification_report.json"),
        "summary": os.path.join(output_dir, "pipeline_summary.json"),
    }
    write_json_atomic(paths["lineage"], bundle["lineage"])
    write_json_atomic(paths["notifications"], bundle["notifications"])
    write_json_atomic(paths["tombstones"], bundle["tombstones"])
    write_json_atomic(paths["reconciliation"], bundle["reconciliation"])
    write_json_atomic(paths["diagnostic_json"], bundle["diagnostic"])
    with open(paths["diagnostic_markdown"], "w", encoding="utf-8") as handle:
        handle.write(render_diagnostic_markdown(bundle["diagnostic"]))
    if bundle.get("verification") is not None:
        write_json_atomic(paths["verification"], bundle["verification"])
    write_json_atomic(paths["summary"], pipeline_summary(bundle))
    return paths
