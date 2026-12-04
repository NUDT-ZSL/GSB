"""Event-time window planning and recomputable aggregation."""

from __future__ import annotations

import math
from typing import Any

from .config import PipelineConfig, TideConfig
from .timeutil import compact_timestamp, format_timestamp


WINDOW_FIELDS = [
    "batch_id",
    "site_id",
    "segment_id",
    "window_id",
    "window_start",
    "window_end",
    "window_width_seconds",
    "window_step_seconds",
    "matched_report_count",
    "considered_report_count",
    "raw_report_count",
    "valid_count",
    "late_supplement_count",
    "late_discarded_count",
    "anomaly_count",
    "anomaly_total_in_window",
    "anomaly_ratio",
    "is_untrusted",
    "mean_reading",
    "range_reading",
    "min_reading",
    "max_reading",
    "production_policy",
]

REVISION_FIELDS = [
    "batch_id",
    "window_id",
    "segment_id",
    "revision_seq",
    "stage",
    "pool_report_count",
    "anomaly_count",
    "valid_count",
    "late_supplement_count",
    "anomaly_ratio",
    "is_untrusted",
    "mean_reading",
    "range_reading",
    "min_reading",
    "max_reading",
]


def enrich_anomaly(reports: list[dict[str, Any]], tide: TideConfig) -> None:
    for report in reports:
        baseline = tide.site_baselines.get(report["site_id"])
        if baseline is None:
            raise ValueError(f"missing tide baseline for site {report['site_id']}")
        deviation = abs(float(report["reading"]) - baseline)
        report["baseline_reading"] = baseline
        report["deviation"] = deviation
        report["is_anomaly"] = bool(deviation > tide.deviation_threshold + 1e-9)
        report["tide_threshold"] = tide.deviation_threshold
        if report["is_anomaly"]:
            report["anomaly_reason"] = (
                f"abs(reading-baseline)={deviation:.3f} > threshold={tide.deviation_threshold:.3f}"
            )
        else:
            report["anomaly_reason"] = ""


def window_memberships(report: dict[str, Any], config: PipelineConfig) -> list[dict[str, Any]]:
    """Return all grid windows containing an event.

    Window starts are aligned to ``window_origin`` and advance by
    ``window_step_seconds``; each window has length ``window_width_seconds``.
    When width equals step (the deterministic sample), each event has exactly
    one canonical tumbling window.
    """

    origin = config.window_origin
    step = config.window_step_seconds
    width = config.window_width_seconds
    event_epoch = int(report["event_epoch"])
    relative = event_epoch - origin
    last_k = math.floor(relative / step)
    first_k = math.floor((relative - width) / step) + 1

    memberships: list[dict[str, Any]] = []
    for index in range(first_k, last_k + 1):
        start = origin + index * step
        end = start + width
        if start <= event_epoch < end:
            memberships.append(
                {
                    "start_epoch": start,
                    "end_epoch": end,
                    "window_id": (
                        f"W-{report['site_id']}-{report['assigned_segment_id']}-{compact_timestamp(start)}"
                    ),
                    "primary": index == last_k,
                }
            )
    if not memberships:
        raise RuntimeError(f"no window membership for report {report['report_id']}")
    return memberships


def attach_windows(reports: list[dict[str, Any]], config: PipelineConfig) -> None:
    for report in reports:
        if report.get("assignment_status") != "matched":
            report["window_memberships"] = []
            report["window_id"] = ""
            continue
        memberships = window_memberships(report, config)
        report["window_memberships"] = memberships
        primary = next((item for item in memberships if item["primary"]), memberships[-1])
        report["window_id"] = primary["window_id"]


def _reading_statistics(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"valid_count": 0, "mean_reading": None, "range_reading": None, "min_reading": None, "max_reading": None}
    return {
        "valid_count": len(values),
        "mean_reading": round(sum(values) / len(values), 6),
        "range_reading": round(max(values) - min(values), 6),
        "min_reading": round(min(values), 6),
        "max_reading": round(max(values), 6),
    }


def _snapshot(members: list[dict[str, Any]], stage: str, anomaly_ratio_threshold: float) -> dict[str, Any]:
    if stage == "pre_late":
        pool = [report for report in members if report.get("late_status") == "on_time"]
    else:
        pool = [report for report in members if report.get("late_status") != "late_discarded"]

    anomaly_reports = [report for report in pool if report.get("is_anomaly")]
    valid_reports = [report for report in pool if not report.get("is_anomaly")]
    readings = [float(report["reading"]) for report in valid_reports]
    statistics_payload = _reading_statistics(readings)
    considered = len(pool)
    anomaly_count = len(anomaly_reports)
    ratio = round(anomaly_count / considered, 6) if considered else 0.0
    untrusted = considered > 0 and anomaly_count / considered > anomaly_ratio_threshold + 1e-12
    return {
        "pool_report_count": considered,
        "anomaly_count": anomaly_count,
        "valid_count": int(statistics_payload["valid_count"]),
        "late_supplement_count": sum(
            1 for report in pool if report.get("late_status") == "late_backfill"
        ),
        "anomaly_ratio": ratio,
        "is_untrusted": bool(untrusted),
        "mean_reading": statistics_payload["mean_reading"],
        "range_reading": statistics_payload["range_reading"],
        "min_reading": statistics_payload["min_reading"],
        "max_reading": statistics_payload["max_reading"],
    }


def build_window_results(
    reports: list[dict[str, Any]], config: PipelineConfig, batch_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    buckets: dict[tuple[str, int], dict[str, Any]] = {}
    for report in reports:
        if report.get("assignment_status") != "matched":
            continue
        for membership in report.get("window_memberships", []):
            key = (report["assigned_segment_id"], int(membership["start_epoch"]))
            bucket = buckets.setdefault(
                key,
                {
                    "site_id": report["site_id"],
                    "segment_id": report["assigned_segment_id"],
                    "window_id": membership["window_id"],
                    "start_epoch": int(membership["start_epoch"]),
                    "end_epoch": int(membership["end_epoch"]),
                    "reports": [],
                },
            )
            bucket["reports"].append(report)

    window_rows: list[dict[str, Any]] = []
    revision_rows: list[dict[str, Any]] = []
    ordered_keys = sorted(buckets, key=lambda key: (key[0], key[1]))

    for key in ordered_keys:
        bucket = buckets[key]
        members = sorted(
            bucket["reports"], key=lambda report: (int(report["event_epoch"]), report["report_id"])
        )
        final_snapshot = _snapshot(members, "post_late", config.anomaly_ratio_threshold)
        pre_snapshot = _snapshot(members, "pre_late", config.anomaly_ratio_threshold)

        window_rows.append(
            {
                "batch_id": batch_id,
                "site_id": bucket["site_id"],
                "segment_id": bucket["segment_id"],
                "window_id": bucket["window_id"],
                "window_start": format_timestamp(bucket["start_epoch"]),
                "window_end": format_timestamp(bucket["end_epoch"]),
                "window_width_seconds": config.window_width_seconds,
                "window_step_seconds": config.window_step_seconds,
                "matched_report_count": len(members),
                "considered_report_count": final_snapshot["pool_report_count"],
                "raw_report_count": final_snapshot["pool_report_count"],
                "valid_count": final_snapshot["valid_count"],
                "late_supplement_count": final_snapshot["late_supplement_count"],
                "late_discarded_count": sum(
                    1 for report in members if report.get("late_status") == "late_discarded"
                ),
                "anomaly_count": final_snapshot["anomaly_count"],
                "anomaly_total_in_window": sum(1 for report in members if report.get("is_anomaly")),
                "anomaly_ratio": final_snapshot["anomaly_ratio"],
                "is_untrusted": final_snapshot["is_untrusted"],
                "mean_reading": final_snapshot["mean_reading"],
                "range_reading": final_snapshot["range_reading"],
                "min_reading": final_snapshot["min_reading"],
                "max_reading": final_snapshot["max_reading"],
                "production_policy": "recompute_from_all_admitted_records_after_late_backfill",
            }
        )

        for revision_seq, stage, snapshot in [
            (0, "pre_late_on_time_only", pre_snapshot),
            (1, "post_late_recomputed", final_snapshot),
        ]:
            revision_rows.append(
                {
                    "batch_id": batch_id,
                    "window_id": bucket["window_id"],
                    "segment_id": bucket["segment_id"],
                    "revision_seq": revision_seq,
                    "stage": stage,
                    **snapshot,
                }
            )

    return window_rows, revision_rows
