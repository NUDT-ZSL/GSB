"""End-to-end acceptance checks against frozen fixed-seed annotations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .diagnostics import write_diagnostic_html
from .sample import build_annotations
from .util import first_difference


def verify_sample(
    project_data: dict[str, Any],
    annotations: dict[str, Any],
    *,
    diagnostic_path: Path | None = None,
) -> dict[str, Any]:
    actual = build_annotations(project_data)
    truth_differences = first_difference(actual, annotations, "$")
    revision_checks = [
        {
            "revision_id": item["revision_id"],
            "affected_components": item["affected_components"],
            "consistent": item["consistent"],
            "difference_count": item["difference_count"],
            "status": "PASS"
            if item["consistent"] and item["difference_count"] == 0
            else "FAIL",
        }
        for item in actual["revisions"]
    ]
    undo_checks = [
        {
            "scenario_id": item["scenario_id"],
            "status": "PASS"
            if item["status"] == "UNDONE"
            and item["consistent"]
            and item["incremental_recheck_consistent"]
            else "FAIL",
            "consistent": item["consistent"],
            "restored_step": item["restored_step"],
            "field_difference_count": item["field_difference_count"],
        }
        for item in actual["undo"]
    ]
    diagnostics = None
    if diagnostic_path is not None:
        output = write_diagnostic_html(project_data, diagnostic_path)
        diagnostics = {
            "status": "PASS",
            "path": str(output),
            "bytes": output.stat().st_size,
        }
    checks = [
        {
            "name": "fixed_seed_annotation_truth",
            "status": "PASS" if not truth_differences else "FAIL",
            "difference_count": len(truth_differences),
        },
        {
            "name": "revision_incremental_equals_full",
            "status": "PASS"
            if all(item["status"] == "PASS" for item in revision_checks)
            else "FAIL",
            "details": revision_checks,
        },
        {
            "name": "undo_replay_equals_full",
            "status": "PASS"
            if all(item["status"] == "PASS" for item in undo_checks)
            else "FAIL",
            "details": undo_checks,
        },
    ]
    if diagnostics:
        checks.append({"name": "diagnostic_view", **diagnostics})
    overall = "PASS" if all(item["status"] == "PASS" for item in checks) else "FAIL"
    return {
        "status": overall,
        "project_id": project_data["project_id"],
        "seed": project_data["seed"],
        "checks": checks,
        "truth_difference_count": len(truth_differences),
        "truth_differences": truth_differences,
    }
