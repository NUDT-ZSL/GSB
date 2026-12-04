"""Event-time gap detection with late-record shortening and cross-segment gaps."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from typing import Any

from .config import PipelineConfig
from .timeutil import compact_timestamp, format_timestamp


def estimate_missing_count(duration_seconds: int, frequency_seconds: int) -> int:
    """Estimate unobserved slots between two observed endpoints.

    With nominal interval ``P`` and observed endpoints separated by ``D``,
    there are ``floor(D / P) - 1`` interior slot positions in the usual
    regular schedule.  The result is never negative.
    """

    if frequency_seconds <= 0:
        return 0
    return max(0, int(duration_seconds // frequency_seconds) - 1)


def observed_frequency(event_epochs: list[int], fallback: int) -> int:
    if len(event_epochs) < 2:
        return fallback
    deltas = [right - left for left, right in zip(event_epochs, event_epochs[1:]) if right > left]
    if not deltas:
        return fallback
    return max(1, int(round(statistics.median(deltas))))


def _interval_payload(start: int, end: int, frequency: int, threshold: int) -> dict[str, Any]:
    duration = end - start
    return {
        "start_time": format_timestamp(start),
        "end_time": format_timestamp(end),
        "duration_seconds": duration,
        "is_gap": duration > threshold,
        "estimated_missing_count": estimate_missing_count(duration, frequency),
    }


def _split_with_late(
    start: int,
    end: int,
    late_reports: list[dict[str, Any]],
    frequency: int,
    threshold: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    points = sorted((report["event_epoch"] for report in late_reports), key=lambda value: value)
    cuts = [start]
    cuts.extend(point for point in points if start < point < end)
    cuts.append(end)
    cuts = sorted(set(cuts))
    intervals = [
        _interval_payload(left, right, frequency, threshold)
        for left, right in zip(cuts, cuts[1:])
        if right > left
    ]
    related = [
        report["report_id"]
        for report in sorted(late_reports, key=lambda item: (item["event_epoch"], item["report_id"]))
        if start < report["event_epoch"] < end
    ]
    return intervals, related


def compute_gaps(
    reports: list[dict[str, Any]],
    site_index: dict[str, list[Any]],
    config: PipelineConfig,
) -> list[dict[str, Any]]:
    threshold = config.gap_threshold_seconds
    fallback_frequency = config.report_frequency_interval_seconds
    gap_records: list[dict[str, Any]] = []

    by_segment: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        if report.get("assignment_status") != "matched":
            continue
        by_segment[(report["site_id"], report["assigned_segment_id"])].append(report)

    # Within one site/capacity segment.  The baseline sequence is the
    # arrival-order punctual core; accepted late backfill records are then
    # inserted to show how the original empty interval is shortened.
    for (site_id, segment_id), key_reports in sorted(by_segment.items()):
        core = sorted(
            (report for report in key_reports if report.get("late_status") == "on_time"),
            key=lambda report: (report["event_epoch"], report["report_id"]),
        )
        frequency = observed_frequency([report["event_epoch"] for report in core], fallback_frequency)
        gap_index = 0

        for previous, current in zip(core, core[1:]):
            start = int(previous["event_epoch"])
            end = int(current["event_epoch"])
            duration = end - start
            if duration <= threshold:
                continue
            gap_index += 1
            late_inside = [
                report
                for report in key_reports
                if report.get("late_status") == "late_backfill"
                and start < int(report["event_epoch"]) < end
            ]
            remaining, related_late = _split_with_late(start, end, late_inside, frequency, threshold)
            residual_gaps = [item for item in remaining if item["is_gap"]]
            gap_id = f"GAP-W-{site_id}-{segment_id}-{gap_index:02d}"
            gap_records.append(
                {
                    "gap_id": gap_id,
                    "gap_scope": "within_segment",
                    "site_id": site_id,
                    "from_segment_id": segment_id,
                    "to_segment_id": segment_id,
                    "boundary_time": "",
                    "start_time": format_timestamp(start),
                    "end_time": format_timestamp(end),
                    "start_epoch": start,
                    "end_epoch": end,
                    "duration_seconds": duration,
                    "gap_threshold_seconds": threshold,
                    "observed_interval_seconds": frequency,
                    "estimated_missing_count": estimate_missing_count(duration, frequency),
                    "late_coverage_count": len(late_inside),
                    "shortened_by_late": bool(late_inside),
                    "remaining_intervals_json": json.dumps(
                        remaining, ensure_ascii=False, separators=(",", ":")
                    ),
                    "remaining_gap_count": len(residual_gaps),
                    "remaining_gap_total_seconds": sum(item["duration_seconds"] for item in residual_gaps),
                    "remaining_max_gap_seconds": max(
                        (item["duration_seconds"] for item in residual_gaps), default=0
                    ),
                    "remaining_estimated_missing_count": sum(
                        item["estimated_missing_count"] for item in residual_gaps
                    ),
                    "related_late_report_ids": ";".join(related_late),
                }
            )

    # Adjacent capacity segments on the same site form a separate boundary
    # gap item.  Pairing is by effective-start order in the compiled index.
    for site_id, segments in sorted(site_index.items()):
        site_reports = [report for report in reports if report["site_id"] == site_id]
        matched_site = [report for report in site_reports if report.get("assignment_status") == "matched"]
        site_frequency = observed_frequency(
            sorted(report["event_epoch"] for report in matched_site),
            fallback_frequency,
        )
        ordered_segments = sorted(segments, key=lambda segment: (segment.effective_start, segment.segment_id))

        for earlier, later in zip(ordered_segments, ordered_segments[1:]):
            boundary = int(later.effective_start)
            before_pool = [
                report
                for report in site_reports
                if report.get("assigned_segment_id") == earlier.segment_id
                and int(report["event_epoch"]) < boundary
            ]
            after_pool = [
                report
                for report in site_reports
                if report.get("assigned_segment_id") == later.segment_id
                and int(report["event_epoch"]) >= boundary
            ]
            if not before_pool or not after_pool:
                continue
            previous = max(before_pool, key=lambda report: (report["event_epoch"], report["report_id"]))
            current = min(after_pool, key=lambda report: (report["event_epoch"], report["report_id"]))
            start = int(previous["event_epoch"])
            end = int(current["event_epoch"])
            duration = end - start
            if duration <= threshold:
                continue

            late_inside = [
                report
                for report in site_reports
                if report.get("late_status") == "late_backfill" and start < int(report["event_epoch"]) < end
            ]
            remaining, related_late = _split_with_late(start, end, late_inside, site_frequency, threshold)
            residual_gaps = [item for item in remaining if item["is_gap"]]
            gap_records.append(
                {
                    "gap_id": f"GAP-X-{site_id}-{earlier.segment_id}-{later.segment_id}",
                    "gap_scope": "cross_segment",
                    "site_id": site_id,
                    "from_segment_id": earlier.segment_id,
                    "to_segment_id": later.segment_id,
                    "boundary_time": format_timestamp(boundary),
                    "start_time": format_timestamp(start),
                    "end_time": format_timestamp(end),
                    "start_epoch": start,
                    "end_epoch": end,
                    "duration_seconds": duration,
                    "gap_threshold_seconds": threshold,
                    "observed_interval_seconds": site_frequency,
                    "estimated_missing_count": estimate_missing_count(duration, site_frequency),
                    "late_coverage_count": len(late_inside),
                    "shortened_by_late": bool(late_inside),
                    "remaining_intervals_json": json.dumps(
                        remaining, ensure_ascii=False, separators=(",", ":")
                    ),
                    "remaining_gap_count": len(residual_gaps),
                    "remaining_gap_total_seconds": sum(item["duration_seconds"] for item in residual_gaps),
                    "remaining_max_gap_seconds": max(
                        (item["duration_seconds"] for item in residual_gaps), default=0
                    ),
                    "remaining_estimated_missing_count": sum(
                        item["estimated_missing_count"] for item in residual_gaps
                    ),
                    "related_late_report_ids": ";".join(related_late),
                }
            )

    gap_records.sort(key=lambda row: (row["start_epoch"], row["gap_id"]))
    for index, record in enumerate(gap_records, start=1):
        record["gap_sequence"] = index
    return gap_records
