"""Independent parser/recomputation acceptance checks.

This module deliberately re-implements the small canonical rules while reading
only the generated input files and written result files.  It is used by
``scripts/acceptance_check.py`` and can be invoked after any pipeline run.
"""

from __future__ import annotations

import csv
import json
import math
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def epoch(value: str) -> int:
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    return int(datetime.fromisoformat(text).timestamp())


def compact(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def as_bool(value: str | bool) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes", "y"}


def close_float(actual: Any, expected: float | None, tolerance: float = 1e-6) -> bool:
    if expected is None:
        return actual in {"", None}
    if actual in {"", None}:
        return False
    return abs(float(actual) - float(expected)) <= tolerance + 1e-9 * abs(float(expected))


def estimate_missing(duration: int, frequency: int) -> int:
    return max(0, duration // frequency - 1) if frequency > 0 else 0


def run_acceptance(input_dir: str | Path, output_dir: str | Path, db_path: str | Path | None = None) -> list[str]:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    errors: list[str] = []

    config = json.loads((input_path / "pipeline_config.json").read_text(encoding="utf-8"))
    tide = json.loads((input_path / "tide_thresholds.json").read_text(encoding="utf-8"))
    interval_rows = read_csv(input_path / "capacity_intervals.csv")
    report_rows = read_csv(input_path / "reports.csv")

    origin = epoch(config["window_origin"])
    width = int(config["window_width_seconds"])
    step = int(config["window_step_seconds"])
    late_span = int(config["late_water_span_seconds"])
    gap_threshold = int(config["gap_threshold_seconds"])
    anomaly_ratio_limit = float(config["anomaly_ratio_threshold"])
    tide_limit = float(tide["tide_deviation_threshold"])
    baselines = {site: float(value) for site, value in tide["site_baseline"].items()}

    segments: dict[str, list[dict[str, Any]]] = defaultdict(list)
    segment_by_id: dict[str, dict[str, Any]] = {}
    for row in interval_rows:
        segment = {
            "segment_id": row["segment_id"],
            "site_id": row["site_id"],
            "start": epoch(row["effective_start"]),
            "end": epoch(row["effective_end"]) if row.get("effective_end", "").strip() else None,
            "min": int(float(row["capacity_min"])),
            "max": int(float(row["capacity_max"])),
        }
        segments[segment["site_id"]].append(segment)
        segment_by_id[segment["segment_id"]] = segment
    for site_segments in segments.values():
        site_segments.sort(key=lambda item: (item["start"], item["segment_id"]))

    reports: list[dict[str, Any]] = []
    for row in report_rows:
        site = row["site_id"]
        event_epoch = epoch(row["event_time"])
        arrival_epoch = epoch(row["arrival_time"])
        reading = float(row["reading"])
        baseline = baselines[site]
        deviation = abs(reading - baseline)
        candidates = [
            segment
            for segment in segments.get(site, [])
            if segment["start"] <= event_epoch and (segment["end"] is None or event_epoch < segment["end"])
        ]
        if candidates:
            chosen = max(candidates, key=lambda item: (item["start"], item["segment_id"]))
            assignment = {
                "status": "matched",
                "segment_id": chosen["segment_id"],
                "min": chosen["min"],
                "max": chosen["max"],
                "overlap": len(candidates) > 1,
                "candidates": [item["segment_id"] for item in candidates],
            }
        else:
            assignment = {"status": "unmatched", "segment_id": "", "min": "", "max": "", "overlap": False, "candidates": []}
        reports.append(
            {
                "report_id": row["report_id"],
                "site_id": site,
                "event_time": row["event_time"],
                "arrival_time": row["arrival_time"],
                "event_epoch": event_epoch,
                "arrival_epoch": arrival_epoch,
                "reading": reading,
                "deviation": deviation,
                "anomaly": deviation > tide_limit + 1e-9,
                **assignment,
            }
        )

    # Replay arrival order independently and derive late decisions/window IDs.
    for site in sorted({report["site_id"] for report in reports}):
        site_reports = sorted(
            (report for report in reports if report["site_id"] == site),
            key=lambda report: (report["arrival_epoch"], report["report_id"]),
        )
        watermark: int | None = None
        for report in site_reports:
            event_epoch = report["event_epoch"]
            if watermark is not None and event_epoch < watermark:
                span = watermark - event_epoch
                report["late_span"] = span
                report["late_status"] = "late_backfill" if span <= late_span else "late_discarded"
            else:
                report["late_span"] = 0
                report["late_status"] = "on_time"
                if watermark is None or event_epoch > watermark:
                    watermark = event_epoch
            if report["status"] == "matched":
                report["window_id"] = f"W-{site}-{report['segment_id']}-{compact(origin + math.floor((event_epoch - origin) / step) * step)}"
            else:
                report["window_id"] = ""

    assignments = {row["report_id"]: row for row in read_csv(output_path / "capacity_assignments.csv")}
    if len(assignments) != len(reports):
        errors.append(f"assignment row count {len(assignments)} != report count {len(reports)}")

    for report in reports:
        actual = assignments.get(report["report_id"])
        if actual is None:
            errors.append(f"missing assignment output for {report['report_id']}")
            continue
        if actual["assignment_status"] != report["status"]:
            errors.append(f"{report['report_id']} status {actual['assignment_status']} != {report['status']}")
        if actual["assigned_segment_id"] != report["segment_id"]:
            errors.append(f"{report['report_id']} segment {actual['assigned_segment_id']} != {report['segment_id']}")
        if report["status"] == "matched":
            if int(float(actual["segment_capacity_min"])) != report["min"]:
                errors.append(f"{report['report_id']} wrong capacity min")
            if int(float(actual["segment_capacity_max"])) != report["max"]:
                errors.append(f"{report['report_id']} wrong capacity max")
            if as_bool(actual["overlap_flag"]) != report["overlap"]:
                errors.append(f"{report['report_id']} overlap flag mismatch")
            if set(filter(None, actual["candidate_segment_ids"].split(";"))) != set(report["candidates"]):
                errors.append(f"{report['report_id']} candidate set mismatch")
        if as_bool(actual["is_anomaly"]) != report["anomaly"]:
            errors.append(f"{report['report_id']} anomaly flag mismatch")
        if not close_float(actual["deviation"], round(report["deviation"], 3), 1e-3):
            errors.append(f"{report['report_id']} deviation mismatch")
        if actual["late_status"] != report["late_status"]:
            errors.append(f"{report['report_id']} late status {actual['late_status']} != {report['late_status']}")
        if int(actual["late_span_seconds"]) != report["late_span"]:
            errors.append(f"{report['report_id']} late span mismatch")
        if actual["window_id"] != report["window_id"]:
            errors.append(f"{report['report_id']} window id {actual['window_id']} != {report['window_id']}")

    # Recompute every window bucket and final statistics.
    expected_windows: dict[str, dict[str, Any]] = {}
    for report in reports:
        if report["status"] != "matched":
            continue
        relative = report["event_epoch"] - origin
        last_k = math.floor(relative / step)
        first_k = math.floor((relative - width) / step) + 1
        for index in range(first_k, last_k + 1):
            start = origin + index * step
            end = start + width
            if not (start <= report["event_epoch"] < end):
                continue
            window_id = f"W-{report['site_id']}-{report['segment_id']}-{compact(start)}"
            bucket = expected_windows.setdefault(window_id, {"start": start, "end": end, "members": []})
            bucket["members"].append(report)

    actual_windows = {row["window_id"]: row for row in read_csv(output_path / "windows.csv")}
    if set(actual_windows) != set(expected_windows):
        errors.append(
            f"window id set mismatch: missing={sorted(set(expected_windows) - set(actual_windows))[:5]} "
            f"extra={sorted(set(actual_windows) - set(expected_windows))[:5]}"
        )

    for window_id, expected in expected_windows.items():
        actual = actual_windows.get(window_id)
        if actual is None:
            continue
        members = expected["members"]
        admitted = [report for report in members if report["late_status"] != "late_discarded"]
        valid = [report for report in admitted if not report["anomaly"]]
        anomaly_count = sum(1 for report in admitted if report["anomaly"])
        ratio = anomaly_count / len(admitted) if admitted else 0.0
        expected_untrusted = bool(admitted and ratio > anomaly_ratio_limit + 1e-12)
        if int(actual["matched_report_count"]) != len(members):
            errors.append(f"{window_id} matched count mismatch")
        if int(actual["considered_report_count"]) != len(admitted):
            errors.append(f"{window_id} considered count mismatch")
        if int(actual["valid_count"]) != len(valid):
            errors.append(f"{window_id} valid count mismatch")
        if int(actual["late_supplement_count"]) != sum(r["late_status"] == "late_backfill" for r in admitted):
            errors.append(f"{window_id} late supplement count mismatch")
        if int(actual["late_discarded_count"]) != sum(r["late_status"] == "late_discarded" for r in members):
            errors.append(f"{window_id} late discard count mismatch")
        if int(actual["anomaly_count"]) != anomaly_count:
            errors.append(f"{window_id} anomaly count mismatch")
        if not close_float(actual["anomaly_ratio"], round(ratio, 6)):
            errors.append(f"{window_id} anomaly ratio mismatch")
        if as_bool(actual["is_untrusted"]) != expected_untrusted:
            errors.append(f"{window_id} untrusted flag mismatch")
        expected_mean = sum(r["reading"] for r in valid) / len(valid) if valid else None
        expected_range = max(r["reading"] for r in valid) - min(r["reading"] for r in valid) if valid else None
        if not close_float(actual["mean_reading"], expected_mean):
            errors.append(f"{window_id} mean mismatch: {actual['mean_reading']} != {expected_mean}")
        if not close_float(actual["range_reading"], expected_range):
            errors.append(f"{window_id} range mismatch")

    # Verify before/after revision snapshots by parsing the revision file.
    revisions = read_csv(output_path / "window_revisions.csv")
    revision_map: dict[tuple[str, str], dict[str, str]] = {}
    for row in revisions:
        revision_map[(row["window_id"], row["stage"])] = row
    for window_id, expected in expected_windows.items():
        members = expected["members"]
        for stage, pool in [
            ("pre_late_on_time_only", [r for r in members if r["late_status"] == "on_time"]),
            ("post_late_recomputed", [r for r in members if r["late_status"] != "late_discarded"]),
        ]:
            actual = revision_map.get((window_id, stage))
            if actual is None:
                errors.append(f"missing revision {stage} for {window_id}")
                continue
            valid = [r for r in pool if not r["anomaly"]]
            mean = sum(r["reading"] for r in valid) / len(valid) if valid else None
            if int(actual["valid_count"]) != len(valid):
                errors.append(f"revision {window_id}/{stage} valid count mismatch")
            if not close_float(actual["mean_reading"], mean):
                errors.append(f"revision {window_id}/{stage} mean mismatch")

    # Late discard list must exactly match over-span decisions.
    expected_discards = {r["report_id"]: r for r in reports if r["late_status"] == "late_discarded"}
    actual_discards = {row["report_id"]: row for row in read_csv(output_path / "late_discards.csv")}
    if set(actual_discards) != set(expected_discards):
        errors.append(f"late discard id mismatch expected={set(expected_discards)} actual={set(actual_discards)}")
    for report_id, report in expected_discards.items():
        row = actual_discards.get(report_id)
        if row and int(row["late_span_seconds"]) != report["late_span"]:
            errors.append(f"late discard {report_id} span mismatch")
        if row and row["window_id"] != report["window_id"]:
            errors.append(f"late discard {report_id} window mismatch")

    expected_unmatched = {r["report_id"] for r in reports if r["status"] == "unmatched"}
    actual_unmatched = {row["report_id"] for row in read_csv(output_path / "unmatched_reports.csv")}
    if actual_unmatched != expected_unmatched:
        errors.append("unmatched report set mismatch")

    distribution_rows = read_csv(output_path / "late_span_distribution.csv")
    distribution_totals: dict[tuple[str, str], int] = defaultdict(int)
    for row in distribution_rows:
        distribution_totals[(row["site_id"], row["scope"])] += int(row["count"])
    for site_id in sorted({report["site_id"] for report in reports}):
        expected_distribution = {
            "all_late": sum(
                1 for report in reports if report["site_id"] == site_id and report["late_status"] in {"late_backfill", "late_discarded"}
            ),
            "late_backfill": sum(
                1 for report in reports if report["site_id"] == site_id and report["late_status"] == "late_backfill"
            ),
            "late_discarded": sum(
                1 for report in reports if report["site_id"] == site_id and report["late_status"] == "late_discarded"
            ),
        }
        for scope, expected_count in expected_distribution.items():
            if distribution_totals[(site_id, scope)] != expected_count:
                errors.append(
                    f"late distribution {site_id}/{scope} sum {distribution_totals[(site_id, scope)]} != {expected_count}"
                )

    late_site_rows = {row["site_id"]: row for row in read_csv(output_path / "late_site_summary.csv")}
    for site_id, row in late_site_rows.items():
        site_reports = [report for report in reports if report["site_id"] == site_id]
        expected_backfill = sum(r["late_status"] == "late_backfill" for r in site_reports)
        expected_discard = sum(r["late_status"] == "late_discarded" for r in site_reports)
        if int(row["late_backfill_count"]) != expected_backfill:
            errors.append(f"late site summary {site_id} backfill count mismatch")
        if int(row["late_discard_count"]) != expected_discard:
            errors.append(f"late site summary {site_id} discard count mismatch")

    # Gap recomputation and residual checks.
    actual_gaps = {row["gap_id"]: row for row in read_csv(output_path / "gaps.csv")}
    output_batch_id = None
    output_summary_path = output_path / "batch_summary.json"
    if output_summary_path.exists():
        output_batch_id = json.loads(output_summary_path.read_text(encoding="utf-8")).get("batch_id")
    if output_batch_id:
        for gap_id, row in actual_gaps.items():
            if row.get("batch_id") != output_batch_id:
                errors.append(f"gap {gap_id} batch_id {row.get('batch_id')} != {output_batch_id}")
    expected_gap_ids: set[str] = set()
    by_segment: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        if report["status"] == "matched":
            by_segment[(report["site_id"], report["segment_id"])].append(report)
    for (site_id, segment_id), key_reports in sorted(by_segment.items()):
        core = sorted((r for r in key_reports if r["late_status"] == "on_time"), key=lambda r: r["event_epoch"])
        if len(core) >= 2:
            frequency = int(round(statistics.median([b["event_epoch"] - a["event_epoch"] for a, b in zip(core, core[1:])])))
        else:
            frequency = int(config["report_frequency_interval_seconds"])
        gap_index = 0
        for previous, current in zip(core, core[1:]):
            duration = current["event_epoch"] - previous["event_epoch"]
            if duration <= gap_threshold:
                continue
            gap_index += 1
            gap_id = f"GAP-W-{site_id}-{segment_id}-{gap_index:02d}"
            expected_gap_ids.add(gap_id)
            row = actual_gaps.get(gap_id)
            if row is None:
                errors.append(f"missing expected within gap {gap_id}")
                continue
            _check_gap_row(row, previous["event_epoch"], current["event_epoch"], duration, frequency, key_reports, errors)

    for site_id, site_segments in sorted(segments.items()):
        ordered = sorted(site_segments, key=lambda item: (item["start"], item["segment_id"]))
        site_reports = [r for r in reports if r["site_id"] == site_id and r["status"] == "matched"]
        frequency = int(config["report_frequency_interval_seconds"])
        for earlier, later in zip(ordered, ordered[1:]):
            boundary = later["start"]
            before = [r for r in site_reports if r["segment_id"] == earlier["segment_id"] and r["event_epoch"] < boundary]
            after = [r for r in site_reports if r["segment_id"] == later["segment_id"] and r["event_epoch"] >= boundary]
            if not before or not after:
                continue
            previous = max(before, key=lambda r: (r["event_epoch"], r["report_id"]))
            current = min(after, key=lambda r: (r["event_epoch"], r["report_id"]))
            duration = current["event_epoch"] - previous["event_epoch"]
            if duration <= gap_threshold:
                continue
            gap_id = f"GAP-X-{site_id}-{earlier['segment_id']}-{later['segment_id']}"
            expected_gap_ids.add(gap_id)
            row = actual_gaps.get(gap_id)
            if row is None:
                errors.append(f"missing expected cross-segment gap {gap_id}")
                continue
            _check_gap_row(row, previous["event_epoch"], current["event_epoch"], duration, frequency, site_reports, errors, cross=True)

    if set(actual_gaps) != expected_gap_ids:
        errors.append(f"gap id set mismatch missing={sorted(expected_gap_ids - set(actual_gaps))} extra={sorted(set(actual_gaps) - expected_gap_ids)}")

    # Reconciliation account and exception file.
    account_rows = read_csv(output_path / "reconciliation_account.csv")
    segment_accounts = {row["segment_id"]: row for row in account_rows if row["scope"] == "segment"}
    exceptions = read_csv(output_path / "reconciliation_exceptions.csv")
    if exceptions:
        errors.append(f"reconciliation exceptions not empty: {[row.get('segment_id') for row in exceptions]}")

    for segment in interval_rows:
        segment_id = segment["segment_id"]
        row = segment_accounts.get(segment_id)
        if row is None:
            errors.append(f"missing account for {segment_id}")
            continue
        segment_reports = by_segment.get((segment["site_id"], segment_id), [])
        matched = len(segment_reports)
        late_backfill = sum(r["late_status"] == "late_backfill" for r in segment_reports)
        late_discard = sum(r["late_status"] == "late_discarded" for r in segment_reports)
        anomaly_excluded = sum(r["anomaly"] and r["late_status"] != "late_discarded" for r in segment_reports)
        expected_valid = matched - late_discard - anomaly_excluded
        segment_windows = [w for w in actual_windows.values() if w["segment_id"] == segment_id]
        window_valid_total = sum(int(w["valid_count"]) for w in segment_windows)
        incident_gaps = [g for g in actual_gaps.values() if g["from_segment_id"] == segment_id or g["to_segment_id"] == segment_id]
        checks = {
            "matched_reports": matched,
            "late_backfill_count": late_backfill,
            "late_discarded_count": late_discard,
            "anomaly_excluded_count": anomaly_excluded,
            "window_count": len(segment_windows),
            "window_valid_reading_total": window_valid_total,
            "gap_count": len(incident_gaps),
            "expected_window_valid_reports": expected_valid,
            "reconciliation_difference": expected_valid - window_valid_total,
        }
        for field, expected_value in checks.items():
            if int(row[field]) != int(expected_value):
                errors.append(f"account {segment_id}.{field}={row[field]} != recomputed {expected_value}")
        if row["reconciliation_status"] != "balanced":
            errors.append(f"account {segment_id} not balanced: {row['reconciliation_status']}")

    if db_path is not None and Path(db_path).exists():
        batch_id = None
        summary_path = output_path / "batch_summary.json"
        if summary_path.exists():
            try:
                batch_id = json.loads(summary_path.read_text(encoding="utf-8")).get("batch_id")
            except json.JSONDecodeError:
                batch_id = None
        conn = sqlite3.connect(str(db_path))
        try:
            for table, expected_count in [
                ("segment_accounts", len(segment_accounts)),
                ("late_discards", len(expected_discards)),
                ("unmatched_reports", len(expected_unmatched)),
                ("gaps", len(actual_gaps)),
            ]:
                if batch_id:
                    actual_count = conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE batch_id = ?", (batch_id,)
                    ).fetchone()[0]
                else:
                    actual_count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                if actual_count != expected_count:
                    errors.append(f"SQLite {table} count {actual_count} != output {expected_count}")
        finally:
            conn.close()

    return errors


def _check_gap_row(
    row: dict[str, str],
    start: int,
    end: int,
    duration: int,
    frequency: int,
    key_reports: list[dict[str, Any]],
    errors: list[str],
    cross: bool = False,
) -> None:
    if epoch(row["start_time"]) != start or epoch(row["end_time"]) != end:
        errors.append(f"gap {row['gap_id']} endpoints mismatch")
    if int(row["duration_seconds"]) != duration:
        errors.append(f"gap {row['gap_id']} duration mismatch")
    if int(row["estimated_missing_count"]) != estimate_missing(duration, int(row["observed_interval_seconds"])):
        errors.append(f"gap {row['gap_id']} missing estimate formula mismatch")
    late_inside = [
        r for r in key_reports if r.get("late_status") == "late_backfill" and start < r["event_epoch"] < end
    ]
    if int(row["late_coverage_count"]) != len(late_inside):
        errors.append(f"gap {row['gap_id']} late coverage count mismatch")
    if as_bool(row["shortened_by_late"]) != bool(late_inside):
        errors.append(f"gap {row['gap_id']} shortened flag mismatch")
    remaining = json.loads(row["remaining_intervals_json"])
    if sum(item["duration_seconds"] for item in remaining) != duration:
        errors.append(f"gap {row['gap_id']} residual intervals do not sum to original duration")
    related = set(filter(None, row["related_late_report_ids"].split(";")))
    if related != {r["report_id"] for r in late_inside}:
        errors.append(f"gap {row['gap_id']} related late ids mismatch")
    if cross and row["gap_scope"] != "cross_segment":
        errors.append(f"gap {row['gap_id']} should be cross_segment")
    if not cross and row["gap_scope"] != "within_segment":
        errors.append(f"gap {row['gap_id']} should be within_segment")
