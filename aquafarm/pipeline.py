"""End-to-end deterministic connection, aggregation, reporting and storage."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .capacity import build_site_index, compile_index_payload, load_capacity_segments, assign_report
from .config import PipelineConfig, TideConfig
from .gaps import compute_gaps
from .io_utils import read_csv_rows, sha256_file, write_csv, write_json
from .reconcile import (
    ACCOUNT_FIELDS,
    ANOMALY_FIELDS,
    EXCEPTION_FIELDS,
    build_anomaly_summary,
    build_reconciliation,
)
from .replay import apply_arrival_watermark
from .storage import Storage
from .timeutil import parse_timestamp
from .windows import REVISION_FIELDS, WINDOW_FIELDS, attach_windows, build_window_results, enrich_anomaly


ASSIGNMENT_FIELDS = [
    "batch_id",
    "report_id",
    "site_id",
    "event_time",
    "arrival_time",
    "arrival_sequence_global",
    "site_arrival_sequence",
    "reading",
    "baseline_reading",
    "deviation",
    "tide_threshold",
    "is_anomaly",
    "anomaly_reason",
    "assignment_status",
    "assigned_segment_id",
    "segment_capacity_min",
    "segment_capacity_max",
    "overlap_flag",
    "candidate_segment_ids",
    "overlap_segment_ids",
    "assignment_reason",
    "late_status",
    "late_span_seconds",
    "late_accepted",
    "window_id",
    "record_kind",
    "scenario_note",
]

LATE_DISCARD_FIELDS = [
    "batch_id",
    "report_id",
    "site_id",
    "assigned_segment_id",
    "segment_capacity_min",
    "segment_capacity_max",
    "event_time",
    "arrival_time",
    "late_span_seconds",
    "late_water_span_seconds",
    "window_id",
    "reading",
    "deviation",
    "is_anomaly",
    "late_reason",
]

UNMATCHED_FIELDS = [
    "batch_id",
    "report_id",
    "site_id",
    "event_time",
    "arrival_time",
    "reading",
    "assignment_reason",
    "record_kind",
    "scenario_note",
]

LATE_SITE_FIELDS = [
    "batch_id",
    "site_id",
    "late_report_count",
    "late_backfill_count",
    "late_discard_count",
    "span_min_seconds",
    "span_max_seconds",
    "span_mean_seconds",
    "discard_span_min_seconds",
    "discard_span_max_seconds",
    "discard_span_mean_seconds",
    "span_distribution_json",
]

LATE_DISTRIBUTION_FIELDS = [
    "batch_id",
    "site_id",
    "scope",
    "bucket_index",
    "bucket_label",
    "span_min_seconds",
    "span_max_seconds",
    "count",
]

GAP_FIELDS = [
    "batch_id",
    "gap_sequence",
    "gap_id",
    "gap_scope",
    "site_id",
    "from_segment_id",
    "to_segment_id",
    "boundary_time",
    "start_time",
    "end_time",
    "duration_seconds",
    "gap_threshold_seconds",
    "observed_interval_seconds",
    "estimated_missing_count",
    "late_coverage_count",
    "shortened_by_late",
    "remaining_gap_count",
    "remaining_gap_total_seconds",
    "remaining_max_gap_seconds",
    "remaining_estimated_missing_count",
    "remaining_intervals_json",
    "related_late_report_ids",
]

HISTORY_FIELDS = [
    "batch_id",
    "append_order",
    "site_id",
    "segment_id",
    "matched_reports",
    "late_backfill_count",
    "late_discarded_count",
    "anomaly_excluded_count",
    "gap_count",
    "window_count",
    "reconciliation_status",
]


def normalize_reports(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for row in rows:
        report_id = row["report_id"].strip()
        if report_id in seen_ids:
            raise ValueError(f"duplicate report_id in input: {report_id}")
        seen_ids.add(report_id)
        reports.append(
            {
                "report_id": report_id,
                "site_id": row["site_id"].strip(),
                "event_time": row["event_time"].strip(),
                "arrival_time": row["arrival_time"].strip(),
                "event_epoch": parse_timestamp(row["event_time"]),
                "arrival_epoch": parse_timestamp(row["arrival_time"]),
                "reading": float(row["reading"]),
                "record_kind": row.get("record_kind", ""),
                "scenario_note": row.get("scenario_note", ""),
            }
        )
    return reports


def _late_buckets() -> list[tuple[int | None, int | None, str]]:
    return [
        (0, 1800, "[0s,1800s)"),
        (1800, 3600, "[1800s,3600s)"),
        (3600, 5400, "[3600s,5400s)"),
        (5400, 7200, "[5400s,7200s)"),
        (7200, None, "(7200s,+inf)"),
    ]


def build_late_outputs(
    reports: list[dict[str, Any]], batch_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    late_reports = [report for report in reports if report.get("late_status") in {"late_backfill", "late_discarded"}]
    discard_rows: list[dict[str, Any]] = []
    for report in sorted(late_reports, key=lambda item: (item["site_id"], item["report_id"])):
        if report["late_status"] != "late_discarded":
            continue
        discard_rows.append(
            {
                "batch_id": batch_id,
                "report_id": report["report_id"],
                "site_id": report["site_id"],
                "assigned_segment_id": report.get("assigned_segment_id", ""),
                "segment_capacity_min": report.get("segment_capacity_min", ""),
                "segment_capacity_max": report.get("segment_capacity_max", ""),
                "event_time": report["event_time"],
                "arrival_time": report["arrival_time"],
                "late_span_seconds": report["late_span_seconds"],
                "late_water_span_seconds": report["late_water_span_seconds"],
                "window_id": report.get("window_id", ""),
                "reading": report["reading"],
                "deviation": round(float(report.get("deviation", 0.0)), 3),
                "is_anomaly": bool(report.get("is_anomaly")),
                "late_reason": "event-watermark lag exceeds configured late_water_span_seconds",
            }
        )

    summary_rows: list[dict[str, Any]] = []
    distribution_rows: list[dict[str, Any]] = []
    for site_id in sorted({report["site_id"] for report in reports}):
        site_late = [report for report in late_reports if report["site_id"] == site_id]
        backfills = [report for report in site_late if report["late_status"] == "late_backfill"]
        discards = [report for report in site_late if report["late_status"] == "late_discarded"]
        spans = [int(report["late_span_seconds"]) for report in site_late]
        discard_spans = [int(report["late_span_seconds"]) for report in discards]
        distribution_payload: list[dict[str, Any]] = []

        for scope, scope_reports in [
            ("all_late", site_late),
            ("late_backfill", backfills),
            ("late_discarded", discards),
        ]:
            scope_spans = [int(report["late_span_seconds"]) for report in scope_reports]
            for bucket_index, (lower, upper, label) in enumerate(_late_buckets(), start=1):
                count = sum(
                    1
                    for span in scope_spans
                    if (lower is None or span >= lower)
                    and (upper is None or span < upper)
                )
                bucket_row = {
                    "batch_id": batch_id,
                    "site_id": site_id,
                    "scope": scope,
                    "bucket_index": bucket_index,
                    "bucket_label": label,
                    "span_min_seconds": lower if lower is not None else "",
                    "span_max_seconds": upper if upper is not None else "",
                    "count": count,
                }
                distribution_rows.append(bucket_row)
                if scope == "all_late":
                    distribution_payload.append(
                        {"bucket": label, "min": lower, "max": upper, "count": count}
                    )

        summary_rows.append(
            {
                "batch_id": batch_id,
                "site_id": site_id,
                "late_report_count": len(site_late),
                "late_backfill_count": len(backfills),
                "late_discard_count": len(discards),
                "span_min_seconds": min(spans) if spans else 0,
                "span_max_seconds": max(spans) if spans else 0,
                "span_mean_seconds": round(sum(spans) / len(spans), 3) if spans else 0.0,
                "discard_span_min_seconds": min(discard_spans) if discard_spans else 0,
                "discard_span_max_seconds": max(discard_spans) if discard_spans else 0,
                "discard_span_mean_seconds": round(sum(discard_spans) / len(discard_spans), 3)
                if discard_spans
                else 0.0,
                "span_distribution_json": json.dumps(distribution_payload, ensure_ascii=False, separators=(",", ":")),
            }
        )

    return discard_rows, summary_rows, distribution_rows


def build_assignment_rows(reports: list[dict[str, Any]], batch_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for report in sorted(reports, key=lambda item: item["report_id"]):
        rows.append(
            {
                "batch_id": batch_id,
                "report_id": report["report_id"],
                "site_id": report["site_id"],
                "event_time": report["event_time"],
                "arrival_time": report["arrival_time"],
                "arrival_sequence_global": report.get("arrival_sequence_global", ""),
                "site_arrival_sequence": report.get("site_arrival_sequence", ""),
                "reading": report["reading"],
                "baseline_reading": report.get("baseline_reading", ""),
                "deviation": round(float(report.get("deviation", 0.0)), 3),
                "tide_threshold": report.get("tide_threshold", ""),
                "is_anomaly": bool(report.get("is_anomaly")),
                "anomaly_reason": report.get("anomaly_reason", ""),
                "assignment_status": report.get("assignment_status", ""),
                "assigned_segment_id": report.get("assigned_segment_id", ""),
                "segment_capacity_min": report.get("segment_capacity_min", ""),
                "segment_capacity_max": report.get("segment_capacity_max", ""),
                "overlap_flag": bool(report.get("overlap_flag", False)),
                "candidate_segment_ids": report.get("candidate_segment_ids", ""),
                "overlap_segment_ids": report.get("overlap_segment_ids", ""),
                "assignment_reason": report.get("assignment_reason", ""),
                "late_status": report.get("late_status", ""),
                "late_span_seconds": report.get("late_span_seconds", ""),
                "late_accepted": bool(report.get("late_accepted", False)),
                "window_id": report.get("window_id", ""),
                "record_kind": report.get("record_kind", ""),
                "scenario_note": report.get("scenario_note", ""),
            }
        )
    return rows


def run_pipeline(
    input_dir: str | Path,
    batch_id: str,
    output_dir: str | Path | None = None,
    db_path: str | Path | None = "data/aquafarm.sqlite3",
    persist: bool = True,
) -> dict[str, Any]:
    input_path = Path(input_dir)
    output_path = Path(output_dir) if output_dir else Path.cwd() / "outputs" / batch_id
    output_path.mkdir(parents=True, exist_ok=True)

    config = PipelineConfig.load(input_path / "pipeline_config.json")
    tide_config = TideConfig.load(input_path)
    segments = load_capacity_segments(read_csv_rows(input_path / "capacity_intervals.csv"))
    site_index = build_site_index(segments)
    reports = normalize_reports(read_csv_rows(input_path / "reports.csv"))

    write_json(output_path / "capacity_index.json", compile_index_payload(site_index))

    for report in reports:
        report.update(assign_report(report, site_index))
    enrich_anomaly(reports, tide_config)
    apply_arrival_watermark(reports, config)
    for report in reports:
        report["late_water_span_seconds"] = config.late_water_span_seconds
    attach_windows(reports, config)

    window_rows, revision_rows = build_window_results(reports, config, batch_id)
    gap_records = compute_gaps(reports, site_index, config)
    for gap_record in gap_records:
        gap_record["batch_id"] = batch_id
    anomaly_rows = build_anomaly_summary(reports, segments, batch_id)
    account_rows, exception_rows, totals = build_reconciliation(
        segments, reports, window_rows, gap_records, batch_id
    )
    late_discard_rows, late_site_rows, late_distribution_rows = build_late_outputs(reports, batch_id)
    assignment_rows = build_assignment_rows(reports, batch_id)
    unmatched_rows = [
        {
            "batch_id": batch_id,
            "report_id": report["report_id"],
            "site_id": report["site_id"],
            "event_time": report["event_time"],
            "arrival_time": report["arrival_time"],
            "reading": report["reading"],
            "assignment_reason": report.get("assignment_reason", ""),
            "record_kind": report.get("record_kind", ""),
            "scenario_note": report.get("scenario_note", ""),
        }
        for report in sorted(reports, key=lambda item: item["report_id"])
        if report.get("assignment_status") == "unmatched"
    ]

    write_csv(output_path / "capacity_assignments.csv", assignment_rows, ASSIGNMENT_FIELDS)
    write_csv(output_path / "windows.csv", window_rows, WINDOW_FIELDS)
    write_csv(output_path / "window_revisions.csv", revision_rows, REVISION_FIELDS)
    write_csv(output_path / "late_discards.csv", late_discard_rows, LATE_DISCARD_FIELDS)
    write_csv(output_path / "late_site_summary.csv", late_site_rows, LATE_SITE_FIELDS)
    write_csv(output_path / "late_span_distribution.csv", late_distribution_rows, LATE_DISTRIBUTION_FIELDS)
    write_csv(output_path / "unmatched_reports.csv", unmatched_rows, UNMATCHED_FIELDS)
    write_csv(output_path / "gaps.csv", gap_records, GAP_FIELDS)
    write_csv(output_path / "anomaly_summary.csv", anomaly_rows, ANOMALY_FIELDS)
    write_csv(output_path / "reconciliation_account.csv", account_rows, ACCOUNT_FIELDS)
    write_csv(output_path / "reconciliation_exceptions.csv", exception_rows, EXCEPTION_FIELDS)

    input_hashes = {
        path.name: sha256_file(path)
        for path in sorted(input_path.iterdir())
        if path.is_file() and path.suffix in {".csv", ".json"}
    }
    input_hash = sha256_file_from_mapping(input_hashes)

    persistence_info: dict[str, Any] = {"enabled": bool(persist and db_path), "accepted": None}
    rejected_batch_ids: list[str] = []
    history_rows: list[dict[str, Any]] = []
    if persist and db_path:
        storage = Storage(db_path)
        try:
            save_result = storage.save_batch(
                batch_id=batch_id,
                seed=config.seed,
                input_hash=input_hash,
                artifact_summary={
                    "input_hashes": input_hashes,
                    "totals": totals,
                    "output_files": [
                        "capacity_index.json",
                        "capacity_assignments.csv",
                        "windows.csv",
                        "window_revisions.csv",
                        "late_discards.csv",
                        "late_site_summary.csv",
                        "late_span_distribution.csv",
                        "unmatched_reports.csv",
                        "gaps.csv",
                        "anomaly_summary.csv",
                        "reconciliation_account.csv",
                        "reconciliation_exceptions.csv",
                    ],
                },
                totals=totals,
                account_rows=[row for row in account_rows if row["scope"] == "segment"],
                late_discards=late_discard_rows,
                unmatched_reports=unmatched_rows,
                gaps=gap_records,
            )
            persistence_info.update(save_result)
            if not save_result["accepted"]:
                rejected_batch_ids.append(batch_id)
            history_rows = storage.segment_history()
        finally:
            storage.close()
        write_csv(output_path / "segment_history.csv", history_rows, HISTORY_FIELDS)

    summary = {
        "batch_id": batch_id,
        "seed": config.seed,
        "input_hashes": input_hashes,
        "totals": totals,
        "persistence": persistence_info,
        "rejected_batch_ids": rejected_batch_ids,
        "output_files": sorted(
            path.name for path in output_path.iterdir() if path.is_file()
        ),
    }
    write_json(output_path / "batch_summary.json", summary)
    return summary


def sha256_file_from_mapping(mapping: dict[str, str]) -> str:
    import hashlib

    digest = hashlib.sha256()
    for name in sorted(mapping):
        digest.update(name.encode("utf-8"))
        digest.update(b":")
        digest.update(mapping[name].encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()
