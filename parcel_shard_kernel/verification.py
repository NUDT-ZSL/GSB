from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .accounting import ACCOUNT_FIELDS, build_account_rows, load_reference, load_result_records
from .sharding import load_shard_declaration
from .utils import read_json, write_json


def verify_run_directory(root: str | Path, run_dir: str | Path) -> dict[str, Any]:
    root = Path(root)
    run_dir = Path(run_dir)
    report = read_json(run_dir / "run_report.json")
    snapshot = read_json(run_dir / "snapshot.json")
    batch = report["batch"]
    manifest = read_json(root / "data" / batch / "manifest.json")
    shard_count = int(report["config"]["shard_count"])
    declaration = load_shard_declaration(root, shard_count)

    measured_by_id = load_result_records(run_dir)
    reference_by_id = load_reference(root / "runs" / "reference" / batch)
    rows = build_account_rows(manifest, measured_by_id, reference_by_id)

    with (run_dir / "sample_account.csv").open("r", encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))

    mismatches: list[dict[str, Any]] = []
    if len(csv_rows) != len(rows):
        mismatches.append({"field": "row_count", "csv": len(csv_rows), "recomputed": len(rows)})

    for csv_row, row in zip(csv_rows, rows):
        for field in ("sample_id", "barcode", "shard_id", "intra_shard_index", "reference_label", "measured_label"):
            csv_value = csv_row[field]
            expected = row[field]
            if field in {"shard_id", "intra_shard_index", "reference_label", "measured_label"}:
                csv_value = int(csv_value)
            if csv_value != expected:
                mismatches.append({"sample_id": row["sample_id"], "field": field, "csv": csv_value, "recomputed": expected})
        for field in ("reference_confidence", "measured_confidence", "relative_confidence_error"):
            if abs(float(csv_row[field]) - float(row[field])) > 1e-12:
                mismatches.append({"sample_id": row["sample_id"], "field": field, "csv": csv_row[field], "recomputed": row[field]})

    summary = read_json(run_dir / "account_summary.json")
    recomputed_summary = {
        "sample_count": len(rows),
        "label_mismatches": sum(not row["label_match"] for row in rows),
        "ownership_mismatches": sum(not row["ownership_match"] for row in rows),
        "max_relative_confidence_error": max(row["relative_confidence_error"] for row in rows),
        "first_violation": next((row["sample_id"] for row in rows if row["violation_reasons"]), None),
        "pass": summary["pass"],
    }
    check = {
        "run_dir": str(run_dir),
        "account_rows_recomputed": len(rows),
        "csv_mismatch_count": len(mismatches),
        "mismatches": mismatches[:20],
        "snapshot_version": snapshot.get("snapshot_format_version"),
        "semantics_version": snapshot.get("semantics_version"),
        "declaration_count_matches": int(snapshot["shard_declaration"]["shard_count"]) == shard_count == int(declaration["shard_count"]),
        "recomputed_summary": recomputed_summary,
        "account_recomputation_pass": not mismatches and summary["pass"] == report["pass"],
    }
    write_json(run_dir / "recomputed_verification.json", check)
    return check
