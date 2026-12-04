"""Two-level anomaly summaries and segment reconciliation accounts."""

from __future__ import annotations

from collections import defaultdict
from typing import Any


ANOMALY_FIELDS = [
    "batch_id",
    "scope",
    "site_id",
    "segment_id",
    "total_reports",
    "anomaly_count",
    "anomaly_rate",
    "matched_reports",
    "matched_anomaly_count",
    "valid_window_readings",
]

ACCOUNT_FIELDS = [
    "batch_id",
    "scope",
    "site_id",
    "segment_id",
    "capacity_min",
    "capacity_max",
    "effective_start",
    "effective_end",
    "matched_reports",
    "overlap_reports",
    "late_backfill_count",
    "late_discarded_count",
    "anomaly_excluded_count",
    "anomaly_total_count",
    "effective_valid_count",
    "window_count",
    "window_valid_reading_total",
    "gap_count",
    "within_gap_count",
    "cross_gap_count",
    "expected_window_valid_reports",
    "reconciliation_difference",
    "reconciliation_status",
    "unmatched_report_count",
]

EXCEPTION_FIELDS = [
    "batch_id",
    "site_id",
    "segment_id",
    "matched_reports",
    "late_discarded_count",
    "anomaly_excluded_count",
    "expected_window_valid_reports",
    "window_valid_reading_total",
    "difference",
    "reason",
]


def build_anomaly_summary(
    reports: list[dict[str, Any]], segments: list[Any], batch_id: str
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_segment: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_site: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for report in reports:
        by_site[report["site_id"]].append(report)
        if report.get("assignment_status") == "matched":
            by_segment[report["assigned_segment_id"]].append(report)

    for segment in sorted(segments, key=lambda item: (item.site_id, item.effective_start, item.segment_id)):
        segment_reports = by_segment.get(segment.segment_id, [])
        anomaly_count = sum(1 for report in segment_reports if report.get("is_anomaly"))
        valid_count = sum(
            1
            for report in segment_reports
            if report.get("late_status") != "late_discarded" and not report.get("is_anomaly")
        )
        rows.append(
            {
                "batch_id": batch_id,
                "scope": "segment",
                "site_id": segment.site_id,
                "segment_id": segment.segment_id,
                "total_reports": len(segment_reports),
                "anomaly_count": anomaly_count,
                "anomaly_rate": round(anomaly_count / len(segment_reports), 6) if segment_reports else 0.0,
                "matched_reports": len(segment_reports),
                "matched_anomaly_count": anomaly_count,
                "valid_window_readings": valid_count,
            }
        )

    for site_id in sorted(by_site):
        site_reports = by_site[site_id]
        anomaly_count = sum(1 for report in site_reports if report.get("is_anomaly"))
        matched_reports = [report for report in site_reports if report.get("assignment_status") == "matched"]
        matched_anomaly = sum(1 for report in matched_reports if report.get("is_anomaly"))
        valid_count = sum(
            1
            for report in matched_reports
            if report.get("late_status") != "late_discarded" and not report.get("is_anomaly")
        )
        rows.append(
            {
                "batch_id": batch_id,
                "scope": "site",
                "site_id": site_id,
                "segment_id": "",
                "total_reports": len(site_reports),
                "anomaly_count": anomaly_count,
                "anomaly_rate": round(anomaly_count / len(site_reports), 6) if site_reports else 0.0,
                "matched_reports": len(matched_reports),
                "matched_anomaly_count": matched_anomaly,
                "valid_window_readings": valid_count,
            }
        )

    return rows


def build_reconciliation(
    segments: list[Any],
    reports: list[dict[str, Any]],
    window_rows: list[dict[str, Any]],
    gap_records: list[dict[str, Any]],
    batch_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    windows_by_segment: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for window in window_rows:
        windows_by_segment[window["segment_id"]].append(window)

    account_rows: list[dict[str, Any]] = []
    exceptions: list[dict[str, Any]] = []

    for segment in sorted(
        segments, key=lambda item: (item.site_id, item.effective_start, item.segment_id)
    ):
        segment_reports = [
            report
            for report in reports
            if report.get("assignment_status") == "matched"
            and report["assigned_segment_id"] == segment.segment_id
        ]
        matched = len(segment_reports)
        overlap_reports = sum(1 for report in segment_reports if report.get("overlap_flag"))
        late_backfill = sum(1 for report in segment_reports if report.get("late_status") == "late_backfill")
        late_discarded = sum(1 for report in segment_reports if report.get("late_status") == "late_discarded")
        anomaly_excluded = sum(
            1
            for report in segment_reports
            if report.get("is_anomaly") and report.get("late_status") != "late_discarded"
        )
        anomaly_total = sum(1 for report in segment_reports if report.get("is_anomaly"))
        effective_valid = sum(
            1
            for report in segment_reports
            if report.get("late_status") != "late_discarded" and not report.get("is_anomaly")
        )

        segment_windows = windows_by_segment.get(segment.segment_id, [])
        window_count = len(segment_windows)
        window_valid_total = sum(int(window["valid_count"]) for window in segment_windows)

        incident_gaps = [
            gap
            for gap in gap_records
            if gap["from_segment_id"] == segment.segment_id
            or gap["to_segment_id"] == segment.segment_id
        ]
        within_gap_count = sum(1 for gap in incident_gaps if gap["gap_scope"] == "within_segment")
        cross_gap_count = sum(1 for gap in incident_gaps if gap["gap_scope"] == "cross_segment")

        expected_valid = matched - late_discarded - anomaly_excluded
        difference = expected_valid - window_valid_total
        status = "balanced" if difference == 0 else "unbalanced"
        if difference != 0:
            exceptions.append(
                {
                    "batch_id": batch_id,
                    "site_id": segment.site_id,
                    "segment_id": segment.segment_id,
                    "matched_reports": matched,
                    "late_discarded_count": late_discarded,
                    "anomaly_excluded_count": anomaly_excluded,
                    "expected_window_valid_reports": expected_valid,
                    "window_valid_reading_total": window_valid_total,
                    "difference": difference,
                    "reason": "matched minus late-discard and anomaly-excluded does not equal window valid count",
                }
            )

        account_rows.append(
            {
                "batch_id": batch_id,
                "scope": "segment",
                "site_id": segment.site_id,
                "segment_id": segment.segment_id,
                "capacity_min": segment.capacity_min,
                "capacity_max": segment.capacity_max,
                "effective_start": _timestamp_text(segment.effective_start),
                "effective_end": _timestamp_text(segment.effective_end),
                "matched_reports": matched,
                "overlap_reports": overlap_reports,
                "late_backfill_count": late_backfill,
                "late_discarded_count": late_discarded,
                "anomaly_excluded_count": anomaly_excluded,
                "anomaly_total_count": anomaly_total,
                "effective_valid_count": effective_valid,
                "window_count": window_count,
                "window_valid_reading_total": window_valid_total,
                "gap_count": len(incident_gaps),
                "within_gap_count": within_gap_count,
                "cross_gap_count": cross_gap_count,
                "expected_window_valid_reports": expected_valid,
                "reconciliation_difference": difference,
                "reconciliation_status": status,
                "unmatched_report_count": "",
            }
        )

    unmatched_count = sum(1 for report in reports if report.get("assignment_status") == "unmatched")
    total_row = {
        "batch_id": batch_id,
        "scope": "batch_total",
        "site_id": "ALL",
        "segment_id": "__BATCH_TOTAL__",
        "capacity_min": "",
        "capacity_max": "",
        "effective_start": "",
        "effective_end": "",
        "matched_reports": sum(row["matched_reports"] for row in account_rows),
        "overlap_reports": sum(row["overlap_reports"] for row in account_rows),
        "late_backfill_count": sum(row["late_backfill_count"] for row in account_rows),
        "late_discarded_count": sum(row["late_discarded_count"] for row in account_rows),
        "anomaly_excluded_count": sum(row["anomaly_excluded_count"] for row in account_rows),
        "anomaly_total_count": sum(row["anomaly_total_count"] for row in account_rows),
        "effective_valid_count": sum(row["effective_valid_count"] for row in account_rows),
        "window_count": sum(row["window_count"] for row in account_rows),
        "window_valid_reading_total": sum(row["window_valid_reading_total"] for row in account_rows),
        "gap_count": len(gap_records),
        "within_gap_count": sum(1 for gap in gap_records if gap["gap_scope"] == "within_segment"),
        "cross_gap_count": sum(1 for gap in gap_records if gap["gap_scope"] == "cross_segment"),
        "expected_window_valid_reports": sum(row["expected_window_valid_reports"] for row in account_rows),
        "reconciliation_difference": sum(row["reconciliation_difference"] for row in account_rows),
        "reconciliation_status": "balanced" if not exceptions else "unbalanced",
        "unmatched_report_count": unmatched_count,
    }
    account_rows.append(total_row)

    totals = {
        "batch_id": batch_id,
        "report_count": len(reports),
        "matched_report_count": total_row["matched_reports"],
        "unmatched_report_count": unmatched_count,
        "overlap_report_count": total_row["overlap_reports"],
        "late_backfill_count": total_row["late_backfill_count"],
        "late_discarded_count": total_row["late_discarded_count"],
        "anomaly_excluded_count": total_row["anomaly_excluded_count"],
        "window_count": total_row["window_count"],
        "gap_count": len(gap_records),
        "within_gap_count": total_row["within_gap_count"],
        "cross_segment_gap_count": total_row["cross_gap_count"],
        "reconciliation_exception_count": len(exceptions),
    }
    return account_rows, exceptions, totals


def _timestamp_text(epoch: int | None) -> str:
    if epoch is None:
        return ""
    from .timeutil import format_timestamp

    return format_timestamp(epoch)
