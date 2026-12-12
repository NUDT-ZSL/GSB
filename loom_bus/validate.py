"""Independent acceptance checks over generated artifacts."""

from __future__ import annotations

import json
import os
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .input import ExternalSorter, iter_events, iter_objects, load_looms, load_subscriptions
from .report import write_json
from .schema import CanonicalEvent, Subscription
from .storage import HandoverStore


def _read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_jsonl(path: str | Path) -> Iterator[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            if isinstance(value, Mapping):
                yield dict(value)


def _subscription_groups(
    subscriptions: Sequence[Subscription],
) -> dict[str, list[Subscription]]:
    grouped: dict[str, list[Subscription]] = defaultdict(list)
    for subscription in subscriptions:
        grouped[subscription.subscriber_id].append(subscription)
    return dict(grouped)


def _event_variety(event: CanonicalEvent, loom_variety: Mapping[str, str]) -> str:
    return event.variety or loom_variety.get(event.loom_id, "")


def _check_deliveries(
    data_dir: Path,
    output_dir: Path,
    event_files: Sequence[Path],
    failures: list[dict[str, Any]],
    chunk_bytes: int = 32 * 1024 * 1024,
) -> dict[str, Any]:
    subscriptions = load_subscriptions(data_dir / "subscriptions.json")
    groups = _subscription_groups(subscriptions)
    channel_order = sorted(groups)
    channel_index = {channel: index for index, channel in enumerate(channel_order)}
    rule_index = {
        (channel, rule.subscription_id): index
        for channel, rules in groups.items()
        for index, rule in enumerate(rules)
    }
    reason_codes = {
        "loom_out_of_range": 0,
        "event_type_not_subscribed": 1,
        "category_not_subscribed": 2,
        "variety_mismatch": 3,
        "not_subscribed": 4,
    }
    loom_rows = load_looms(data_dir / "looms.json")
    loom_variety = {loom.loom_id: loom.variety for loom in loom_rows}

    dispatch_rows: Iterator[dict[str, Any]] = _read_jsonl(
        output_dir / "dispatch_stream.jsonl"
    )
    expected_delivery = {channel: 0 for channel in groups}
    expected_rejection = {channel: 0 for channel in groups}
    mismatches = 0
    checked_events = 0
    checked_decisions = 0

    sorter = ExternalSorter(chunk_bytes=chunk_bytes, temp_dir=output_dir / ".validate-sort")
    for event in iter_events(event_files):
        sorter.add(event)
    try:
        for record in sorter:
            from .input import read_compact_record

            timestamp, values = read_compact_record(record)
            event = CanonicalEvent(timestamp, values)
            checked_events += 1
            variety = _event_variety(event, loom_variety)
            effective = event
            if variety and not event.variety:
                values2 = list(event.values)
                values2[9] = variety
                effective = CanonicalEvent(event.time, tuple(values2))
            loom_num = None
            from .schema import loom_number

            loom_num = loom_number(event.loom_id)
            expected_deliveries: list[tuple[str, int, str]] = []
            expected_filters: list[tuple[str, int, str, str]] = []
            for channel, rules in groups.items():
                matched = None
                reasons: list[str] = []
                for rule in rules:
                    ok, why = rule.matches(effective, loom_num)
                    if ok:
                        matched = rule
                        break
                    reasons.extend(why or ["not_subscribed"])
                checked_decisions += 1
                if matched is not None:
                    expected_delivery[channel] += 1
                    expected_deliveries.append(
                        (channel, expected_delivery[channel], matched.subscription_id)
                    )
                else:
                    expected_rejection[channel] += 1
                    expected_filters.append(
                        (
                            channel,
                            expected_rejection[channel],
                            rules[0].subscription_id,
                            reasons[0] if reasons else "not_subscribed",
                        )
                    )
            try:
                actual_row = next(dispatch_rows)
            except StopIteration:
                mismatches += 1
                failures.append(
                    {
                        "check": "dispatch",
                        "event_id": event.event_id,
                        "problem": "missing_dispatch_row",
                    }
                )
                continue
            actual_deliveries = actual_row.get("d", [])
            actual_filters = actual_row.get("x", [])
            if (
                actual_row.get("e") != event.event_id
                or int(actual_row.get("t", -1)) != event.time
                or len(actual_deliveries) != len(expected_deliveries)
                or len(actual_filters) != len(expected_filters)
            ):
                mismatches += 1
                failures.append(
                    {
                        "check": "dispatch",
                        "event_id": event.event_id,
                        "expected_deliveries": expected_deliveries,
                        "expected_filters": expected_filters,
                        "actual": actual_row,
                    }
                )
                continue
            for expected, actual in zip(expected_deliveries, actual_deliveries):
                if (
                    int(actual[0]) != channel_index[expected[0]]
                    or int(actual[1]) != rule_index[(expected[0], expected[2])]
                    or int(actual[2]) != expected[1]
                ):
                    mismatches += 1
                    failures.append(
                        {
                            "check": "dispatch_delivery",
                            "event_id": event.event_id,
                            "expected": expected,
                            "actual": actual,
                        }
                    )
            for expected, actual in zip(expected_filters, actual_filters):
                if (
                    int(actual[0]) != channel_index[expected[0]]
                    or int(actual[1]) != rule_index[(expected[0], expected[2])]
                    or int(actual[2]) != expected[1]
                    or int(actual[3]) != reason_codes.get(expected[3], 4)
                ):
                    mismatches += 1
                    failures.append(
                        {
                            "check": "dispatch_filter",
                            "event_id": event.event_id,
                            "expected": expected,
                            "actual": actual,
                        }
                    )
    finally:
        sorter.close()

    extras = 0
    try:
        extra_dispatch = next(dispatch_rows)
        extras += 1
        failures.append(
            {
                "check": "dispatch",
                "problem": "extra_dispatch_row",
                "actual": extra_dispatch,
            }
        )
    except StopIteration:
        pass

    return {
        "events_checked": checked_events,
        "decisions_checked": checked_decisions,
        "expected_deliveries": sum(expected_delivery.values()),
        "expected_rejections": sum(expected_rejection.values()),
        "delivery_rejection_mismatches": mismatches,
        "extra_delivery_or_rejection_rows": extras,
        "channels": {
            channel: {
                "delivered": expected_delivery[channel],
                "filtered": expected_rejection[channel],
            }
            for channel in groups
        },
    }


def _check_truth(
    truth: Mapping[str, Any],
    dispositions: Sequence[Mapping[str, Any]],
    failures: list[dict[str, Any]],
) -> dict[str, Any]:
    expected = {
        (row["loom_id"], int(row["start_time"])): row for row in truth.get("stops", [])
    }
    actual = {
        (row["loom_id"], int(row["start_time"])): row for row in dispositions
    }
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    mismatched = 0
    for key in set(expected) & set(actual):
        want = expected[key]
        got = actual[key]
        report_ids = {row.get("event_id") for row in got.get("reports", [])}
        completion_ids = set(got.get("completion_event_ids", []))
        suspended_ids = {
            row.get("task_id") for row in got.get("suspended_tasks", [])
        }
        cancelled_ids = {row.get("task_id") for row in got.get("cancelled_tasks", [])}
        want_reports = set(want.get("report_event_ids", []))
        want_completions = set(want.get("completion_event_ids", []))
        want_tasks = set(want.get("in_flight_task_ids", []))
        if not want_reports <= report_ids:
            mismatched += 1
            failures.append(
                {
                    "check": "truth_reports",
                    "loom_id": key[0],
                    "start_time": key[1],
                    "missing": sorted(want_reports - report_ids),
                }
            )
        if want.get("pending"):
            if got.get("status") == "completed":
                mismatched += 1
                failures.append(
                    {
                        "check": "truth_pending",
                        "loom_id": key[0],
                        "start_time": key[1],
                        "problem": "pending stop was completed",
                    }
                )
        else:
            if got.get("status") != "completed":
                mismatched += 1
                failures.append(
                    {
                        "check": "truth_completion",
                        "loom_id": key[0],
                        "start_time": key[1],
                        "problem": "completed stop is pending",
                    }
                )
            if not want_completions <= completion_ids:
                mismatched += 1
                failures.append(
                    {
                        "check": "truth_completion_ids",
                        "loom_id": key[0],
                        "start_time": key[1],
                        "missing": sorted(want_completions - completion_ids),
                    }
                )
        if not want_tasks <= suspended_ids:
            mismatched += 1
            failures.append(
                {
                    "check": "truth_suspensions",
                    "loom_id": key[0],
                    "start_time": key[1],
                    "missing": sorted(want_tasks - suspended_ids),
                }
            )
        if not want.get("pending") and not want_tasks <= cancelled_ids:
            mismatched += 1
            failures.append(
                {
                    "check": "truth_cancellations",
                    "loom_id": key[0],
                    "start_time": key[1],
                    "missing": sorted(want_tasks - cancelled_ids),
                }
            )
    return {
        "truth_stops": len(expected),
        "actual_stops": len(actual),
        "missing_stops": len(missing),
        "extra_stops": len(extra),
        "truth_mismatches": mismatched,
        "missing_stop_keys": missing[:20],
        "extra_stop_keys": extra[:20],
    }


def _check_query(
    state_db: Path,
    occupancy: Sequence[Mapping[str, Any]],
    dispositions: Sequence[Mapping[str, Any]],
    failures: list[dict[str, Any]],
) -> dict[str, Any]:
    store = HandoverStore(state_db)
    by_loom: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in occupancy:
        by_loom[str(row["loom_id"])].append(row)
    pending = [row for row in dispositions if row.get("status") != "completed"]
    sampled = sorted(by_loom)
    if len(sampled) > 60:
        step = max(1, len(sampled) // 60)
        sampled = sampled[::step]
    for row in pending:
        if str(row["loom_id"]) not in sampled:
            sampled.append(str(row["loom_id"]))
    mismatches = 0
    axis_mismatches = 0
    current_by_axis = {str(row["axis_id"]): row for row in occupancy}
    for loom_id in sampled:
        result = store.query_loom(loom_id)
        actual = sorted(
            (str(row["axis_id"]), str(row["loom_id"])) for row in result["occupancy"]
        )
        expected = sorted(
            (str(row["axis_id"]), str(row["loom_id"])) for row in by_loom.get(loom_id, [])
        )
        if actual != expected:
            mismatches += 1
            failures.append(
                {
                    "check": "query_loom",
                    "loom_id": loom_id,
                    "expected": expected,
                    "actual": actual,
                }
            )
    for axis_id, expected in list(current_by_axis.items())[:200]:
        result = store.query_axis(axis_id)
        actual = result.get("current")
        if actual is None or str(actual.get("loom_id")) != str(expected.get("loom_id")):
            axis_mismatches += 1
            failures.append(
                {
                    "check": "query_axis",
                    "axis_id": axis_id,
                    "expected": expected,
                    "actual": actual,
                }
            )
    store.close()
    return {
        "queried_looms": len(sampled),
        "query_loom_mismatches": mismatches,
        "queried_axes": min(200, len(current_by_axis)),
        "query_axis_mismatches": axis_mismatches,
    }


def _check_handover(
    handover: Mapping[str, Any],
    dispositions: Sequence[Mapping[str, Any]],
    failures: list[dict[str, Any]],
) -> dict[str, Any]:
    released = {row["stop_id"] for row in handover.get("released_set", [])}
    occupying = {row["stop_id"] for row in handover.get("occupying_set", [])}
    overlap = released & occupying
    if overlap:
        failures.append(
            {"check": "handover", "problem": "released_and_occupying_overlap", "ids": sorted(overlap)[:20]}
        )
    expected_completed = {
        row["stop_id"] for row in dispositions if row.get("status") == "completed"
    }
    expected_pending = {
        row["stop_id"] for row in dispositions if row.get("status") != "completed"
    }
    if not expected_pending <= occupying:
        failures.append(
            {
                "check": "handover",
                "problem": "pending_stop_missing_from_occupying_set",
                "missing": sorted(expected_pending - occupying)[:20],
            }
        )
    if released & expected_pending:
        failures.append(
            {
                "check": "handover",
                "problem": "pending_stop_in_released_set",
                "ids": sorted(released & expected_pending)[:20],
            }
        )
    retained = int(handover.get("retained_stop_count", 0))
    required = min(8_000, len(expected_completed))
    if len(released) < required:
        failures.append(
            {
                "check": "handover",
                "problem": "retention_below_8000",
                "retained_released": len(released),
                "required": required,
            }
        )
    return {
        "handover_released": len(released),
        "handover_occupying": len(occupying),
        "handover_overlap": len(overlap),
        "handover_retention_required": required,
        "handover_retention_ok": len(released) >= required,
    }


def validate_artifacts(
    data_dir: str | Path,
    output_dir: str | Path,
    *,
    truth_path: str | Path | None = None,
    skip_delivery_scan: bool = False,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    out = Path(output_dir)
    failures: list[dict[str, Any]] = []

    dispositions = list(_read_jsonl(out / "dispositions.jsonl"))
    occupancy = _read_json(out / "occupancy.json")["occupancy"]
    metrics = _read_json(out / "metrics.json")
    summary = _read_json(out / "summary.json")
    handover = _read_json(out / "handover.json")

    stop_ids = [row["stop_id"] for row in dispositions]
    if len(stop_ids) != len(set(stop_ids)):
        failures.append(
            {
                "check": "dispositions",
                "problem": "duplicate_stop_ids",
                "count": len(stop_ids) - len(set(stop_ids)),
            }
        )
    windows = [(row["loom_id"], int(row["start_time"])) for row in dispositions]
    duplicate_windows = len(windows) - len(set(windows))
    if duplicate_windows:
        failures.append(
            {
                "check": "dispositions",
                "problem": "duplicate_loom_stop_windows",
                "count": duplicate_windows,
            }
        )

    duplicate_cancels = 0
    cancel_not_suspended = 0
    missing_suspensions = 0
    for row in dispositions:
        suspended = {item["task_id"] for item in row.get("suspended_tasks", [])}
        cancelled_list = [item["task_id"] for item in row.get("cancelled_tasks", [])]
        duplicate_cancels += len(cancelled_list) - len(set(cancelled_list))
        cancel_not_suspended += sum(1 for task_id in cancelled_list if task_id not in suspended)
        missing_suspensions += sum(
            1
            for task_id in row.get("in_flight_at_start", [])
            if task_id not in suspended
            and task_id not in {item["task_id"] for item in row.get("completed_tasks", [])}
        )
    if duplicate_cancels:
        failures.append(
            {
                "check": "tasks",
                "problem": "duplicate_cancelled_tasks",
                "count": duplicate_cancels,
            }
        )
    if cancel_not_suspended:
        failures.append(
            {
                "check": "tasks",
                "problem": "cancel_not_suspended",
                "count": cancel_not_suspended,
            }
        )
    if missing_suspensions:
        failures.append(
            {
                "check": "tasks",
                "problem": "missing_in_flight_suspensions",
                "count": missing_suspensions,
            }
        )

    completed_ids = {
        row["stop_id"] for row in dispositions if row.get("status") == "completed"
    }
    residual = [row for row in occupancy if row.get("stop_id") in completed_ids]
    if residual:
        failures.append(
            {
                "check": "occupancy",
                "problem": "residual_completed_stop_occupancy",
                "count": len(residual),
                "sample": residual[:10],
            }
        )

    truth_result = None
    if truth_path is not None:
        truth = _read_json(truth_path)
        truth_result = _check_truth(truth, dispositions, failures)

    delivery_result = {
        "skipped": True,
        "delivery_rejection_mismatches": 0,
        "extra_delivery_or_rejection_rows": 0,
    }
    if not skip_delivery_scan:
        event_files = sorted((data_path / "event_chunks").glob("*.jsonl"))
        if not event_files:
            event_files = [data_path / "events.jsonl"]
        delivery_result = _check_deliveries(
            data_path, out, event_files, failures
        )

    query_result = _check_query(
        Path(summary.get("state_db", out / "state.db")),
        occupancy,
        dispositions,
        failures,
    )
    handover_result = _check_handover(handover, dispositions, failures)

    throughput = float(metrics.get("throughput_events_per_second", 0))
    peak_rss = float(metrics.get("peak_rss_mib", 10_000))
    group_a = throughput >= 60_000 and peak_rss <= 256
    group_b = throughput >= 40_000 and peak_rss <= 160
    if not (group_a or group_b):
        failures.append(
            {
                "check": "resources",
                "problem": "neither_resource_group_passed",
                "throughput": throughput,
                "peak_rss_mib": peak_rss,
            }
        )

    handover_bytes = (out / "handover.json").stat().st_size
    if handover_bytes > 200 * 1024 * 1024:
        failures.append(
            {
                "check": "handover",
                "problem": "retained_content_over_200MiB",
                "bytes": handover_bytes,
            }
        )

    checks = {
        "dispositions": {
            "total": len(dispositions),
            "completed": len(completed_ids),
            "pending": len(dispositions) - len(completed_ids),
            "duplicate_stop_ids": len(stop_ids) - len(set(stop_ids)),
            "duplicate_loom_stop_windows": duplicate_windows,
        },
        "tasks": {
            "duplicate_cancelled_tasks": duplicate_cancels,
            "cancelled_task_not_previously_suspended": cancel_not_suspended,
            "missing_in_flight_suspensions": missing_suspensions,
        },
        "occupancy": {
            "current_rows": len(occupancy),
            "residual_completed_stop_occupancy": len(residual),
        },
        "delivery": delivery_result,
        "query": query_result,
        "handover": {**handover_result, "bytes": handover_bytes},
        "truth": truth_result,
        "resources": {
            "throughput_events_per_second": throughput,
            "peak_rss_mib": peak_rss,
            "group_a": group_a,
            "group_b": group_b,
        },
    }
    result = {
        "schema": "loom-acceptance-v1",
        "passed": not failures,
        "failure_count": len(failures),
        "failures": failures[:200],
        "checks": checks,
    }
    write_json(out / "acceptance.json", result)
    return result
