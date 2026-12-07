"""Telemetry parsing, logical-time alignment, duplicate resolution, and gaps."""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .util import (
    METRIC_ORDER,
    confidence_label,
    iso_time,
    normalize_metric,
    parse_clock,
    read_json_lines,
)


class TelemetryError(ValueError):
    """Raised when an input event cannot be aligned safely."""


def _event_kind(raw: dict[str, Any]) -> str:
    value = raw.get("event_kind")
    if value is None:
        value = raw.get("kind")
    if value is None:
        value = raw.get("type", raw.get("event_type"))
    if value is None:
        obvious_alert = (
            raw.get("alert_type") is not None
            or raw.get("message") is not None
            or (raw.get("severity") is not None and raw.get("metric") is None)
        )
        return "alert" if obvious_alert else "telemetry"
    value = str(value).strip().lower()
    if value in {"alert", "alarm", "warning"}:
        return "alert"
    return "telemetry"


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _inherit_timeline(scaling: dict[str, Any]) -> dict[str, Any]:
    timeline = scaling.get("timeline") if isinstance(scaling.get("timeline"), dict) else {}
    result: dict[str, Any] = {
        "start_tick": timeline.get("start_tick"),
        "end_tick": timeline.get("end_tick"),
        "step_seconds": int(
            timeline.get(
                "step_seconds",
                scaling.get("logical_interval_seconds", 60),
            )
            or 60
        ),
        "start_time": timeline.get("start_time"),
    }
    if result["step_seconds"] <= 0:
        raise TelemetryError("logical interval must be positive")
    return result


def load_events(
    path: str | Path, scaling: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    raw_events = read_json_lines(path)
    timeline = _inherit_timeline(scaling)
    start_epoch = parse_clock(timeline.get("start_time"))

    normalized: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    parse_errors: list[dict[str, Any]] = []

    for source_order, raw in enumerate(raw_events):
        kind = _event_kind(raw)
        event_id = raw.get("event_id") or raw.get("id")
        if not event_id:
            event_id = f"line-{source_order}"
        event_id = str(event_id)

        tick_value = raw.get("logical_tick", raw.get("tick"))
        logical_tick: int | None
        if tick_value is not None:
            try:
                numeric_tick = float(tick_value)
                logical_tick = int(round(numeric_tick))
                if abs(numeric_tick - logical_tick) > 1e-9:
                    raise TelemetryError(
                        f"event {event_id}: logical_tick must be an integer"
                    )
            except (TypeError, ValueError) as error:
                raise TelemetryError(
                    f"event {event_id}: invalid logical_tick {tick_value!r}"
                ) from error
        else:
            logical_time = raw.get("logical_time")
            logical_epoch = parse_clock(logical_time)
            if logical_epoch is None or start_epoch is None:
                raise TelemetryError(
                    f"event {event_id}: need logical_tick or resolvable logical_time/start_time"
                )
            logical_tick = int(
                round((logical_epoch - start_epoch) / float(timeline["step_seconds"]))
            )

        if logical_tick is None:
            raise TelemetryError(f"event {event_id}: missing logical time")

        logical_time_raw = raw.get("logical_time")
        if not logical_time_raw:
            logical_time_raw = iso_time(
                (start_epoch or 0.0) + logical_tick * timeline["step_seconds"]
            )

        if kind == "alert":
            alert = {
                "event_id": event_id,
                "kind": "alert",
                "logical_tick": logical_tick,
                "logical_time": str(logical_time_raw),
                "station_id": raw.get("station_id"),
                "endpoint": raw.get("endpoint"),
                "alert_type": raw.get("alert_type", raw.get("severity", "alert")),
                "severity": raw.get("severity", "warning"),
                "message": raw.get("message", ""),
                "source_order": source_order,
            }
            alerts.append(alert)
            continue

        station_id = raw.get("station_id")
        metric = normalize_metric(raw.get("metric"))
        endpoint = raw.get("endpoint")
        value = _number(raw.get("value"))
        if not station_id:
            raise TelemetryError(f"event {event_id}: telemetry requires station_id")
        if not metric:
            raise TelemetryError(f"event {event_id}: telemetry requires metric")
        if value is None:
            raise TelemetryError(f"event {event_id}: telemetry value is not finite")
        if not endpoint:
            endpoint = raw.get("sensor_endpoint") or f"{station_id}-{metric.upper()}"

        collector_clock = (
            raw.get("collector_clock")
            or raw.get("collector_time")
            or raw.get("arrival_time")
            or raw.get("ingest_time")
            or logical_time_raw
        )
        collector_epoch = parse_clock(collector_clock)
        collector_sort = (
            collector_epoch if collector_epoch is not None else float(source_order)
        )
        normalized.append(
            {
                "event_id": event_id,
                "kind": "telemetry",
                "logical_tick": logical_tick,
                "logical_time": str(logical_time_raw),
                "station_id": str(station_id),
                "metric": metric,
                "endpoint": str(endpoint),
                "value": float(value),
                "collector_clock": collector_clock,
                "collector_epoch": collector_epoch,
                "collector_sort": collector_sort,
                "source_order": source_order,
                "raw": raw,
            }
        )

    if not normalized and not alerts:
        raise TelemetryError(f"{path}: no telemetry or alert events found")
    return normalized, alerts, {"timeline_hint": timeline, "parse_errors": parse_errors}


def _station_metrics(
    scaling: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, list[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    chain = [str(item) for item in scaling.get("station_chain", [])]
    for station in chain:
        result[station]

    for station_doc in scaling.get("stations", []) or []:
        station = str(station_doc.get("station_id", ""))
        if not station:
            continue
        metric_docs = (
            station_doc.get("metrics", {})
            if isinstance(station_doc.get("metrics"), dict)
            else {}
        )
        for metric in metric_docs:
            result[station].add(normalize_metric(metric))
        endpoints = station_doc.get("endpoints", {})
        if isinstance(endpoints, dict):
            for metric in endpoints:
                result[station].add(normalize_metric(metric))

    for service in scaling.get("services", []) or []:
        for indicator in service.get("indicators", []) or []:
            station = str(indicator.get("station_id", ""))
            metric = normalize_metric(indicator.get("metric"))
            if station and metric:
                result[station].add(metric)

    for relation in scaling.get("relations", []) or []:
        station = str(relation.get("station_id", ""))
        target = normalize_metric(relation.get("target_metric"))
        if station and target:
            result[station].add(target)
        driver = normalize_metric(relation.get("driver_metric"))
        if station and driver:
            result[station].add(driver)
        for input_doc in relation.get("inputs", []) or []:
            metric = normalize_metric(input_doc.get("metric"))
            if station and metric:
                result[station].add(metric)

    for event in events:
        result[event["station_id"]].add(event["metric"])

    all_metrics = {metric for metrics in result.values() for metric in metrics}
    # Keep the three required metrics first; preserve deterministic order for
    # any extra metric discovered in input.
    extras = sorted(all_metrics - set(METRIC_ORDER))
    ordered = list(METRIC_ORDER) + extras
    return {
        station: [metric for metric in ordered if metric in result[station]]
        for station in sorted(result)
    }


def _timeline(
    scaling: dict[str, Any],
    events: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
) -> dict[str, Any]:
    hint = _inherit_timeline(scaling)
    ticks = [event["logical_tick"] for event in events]
    ticks.extend(alert["logical_tick"] for alert in alerts)
    start_tick = hint["start_tick"]
    end_tick = hint["end_tick"]
    if start_tick is None:
        start_tick = min(ticks) if ticks else 0
    if end_tick is None:
        end_tick = max(ticks) if ticks else start_tick
    start_tick = min(int(start_tick), min(ticks) if ticks else int(start_tick))
    end_tick = max(int(end_tick), max(ticks) if ticks else int(end_tick))
    if end_tick < start_tick:
        raise TelemetryError("timeline end_tick precedes start_tick")
    step = int(hint["step_seconds"])

    start_epoch = parse_clock(hint.get("start_time"))
    event_times = {
        event["logical_tick"]: event["logical_time"]
        for event in sorted(events, key=lambda item: item["source_order"])
    }
    if start_epoch is not None:
        start_time = iso_time(start_epoch)
        times = [
            iso_time(start_epoch + tick * step)
            for tick in range(start_tick, end_tick + 1)
        ]
    else:
        populated = [
            (tick, parse_clock(time_value))
            for tick, time_value in event_times.items()
            if parse_clock(time_value) is not None
        ]
        if populated:
            anchor_tick, anchor_epoch = min(populated, key=lambda item: item[0])
            start_epoch = anchor_epoch - anchor_tick * step
            start_time = iso_time(start_epoch)
            times = [
                iso_time(start_epoch + tick * step)
                for tick in range(start_tick, end_tick + 1)
            ]
        else:
            start_time = None
            times = [event_times.get(tick, f"tick:{tick}") for tick in range(start_tick, end_tick + 1)]

    return {
        "start_tick": start_tick,
        "end_tick": end_tick,
        "step_seconds": step,
        "start_time": start_time,
        "ticks": list(range(start_tick, end_tick + 1)),
        "times": times,
        "duration_minutes": (end_tick - start_tick + 1) * step / 60.0,
    }


def _endpoint_registry(scaling: dict[str, Any]) -> dict[tuple[str, str], str]:
    result: dict[tuple[str, str], str] = {}
    for station_doc in scaling.get("stations", []) or []:
        station = str(station_doc.get("station_id", ""))
        endpoints = station_doc.get("endpoints", {})
        if isinstance(endpoints, dict):
            for metric, endpoint in endpoints.items():
                result[(station, normalize_metric(metric))] = str(endpoint)
    return result


def align_events(
    events: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    scaling: dict[str, Any],
) -> dict[str, Any]:
    timeline = _timeline(scaling, events, alerts)
    chain = [str(item) for item in scaling.get("station_chain", [])]
    if not chain:
        chain = sorted({event["station_id"] for event in events})
    station_metrics = _station_metrics(scaling, events)
    # Preserve first-seen station order beyond the declared chain.
    extra_stations = sorted(set(station_metrics) - set(chain))
    chain.extend(extra_stations)

    endpoints = _endpoint_registry(scaling)
    for event in events:
        endpoints.setdefault((event["station_id"], event["metric"]), event["endpoint"])

    groups: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        key = (event["station_id"], event["metric"], event["logical_tick"])
        groups[key].append(event)

    observed: dict[tuple[str, str, int], dict[str, Any]] = {}
    duplicate_records: list[dict[str, Any]] = []
    for (station, metric, tick), candidates in groups.items():
        winner = max(
            candidates,
            key=lambda item: (
                item["collector_sort"],
                item["source_order"],
                item["event_id"],
            ),
        )
        covered = [item for item in candidates if item is not winner]
        winner_record = {
            "value": winner["value"],
            "event_id": winner["event_id"],
            "endpoint": winner["endpoint"],
            "collector_clock": winner["collector_clock"],
            "collector_epoch": winner["collector_epoch"],
            "overridden_event_ids": [item["event_id"] for item in covered],
            "overridden_records": [
                {
                    "event_id": item["event_id"],
                    "value": item["value"],
                    "collector_clock": item["collector_clock"],
                    "reason": "采集端时钟较早，被较晚记录覆盖",
                }
                for item in covered
            ],
            "logical_tick": tick,
        }
        observed[(station, metric, tick)] = winner_record
        if covered:
            duplicate_records.append(
                {
                    "station_id": station,
                    "metric": metric,
                    "endpoint": winner["endpoint"],
                    "logical_tick": tick,
                    "winner_event_id": winner["event_id"],
                    "winner_collector_clock": winner["collector_clock"],
                    "winner_value": winner["value"],
                    "covered_event_ids": [item["event_id"] for item in covered],
                    "covered_records": winner_record["overridden_records"],
                    "selection_rule": "同一闸站同一指标同一逻辑时刻取采集端时钟较晚者",
                }
            )

    series: dict[str, dict[str, Any]] = {}
    missing_intervals: list[dict[str, Any]] = []
    ticks = timeline["ticks"]
    times = dict(zip(ticks, timeline["times"]))

    for station in chain:
        for metric in station_metrics.get(station, []):
            observed_for_series = {
                tick: record
                for (item_station, item_metric, tick), record in observed.items()
                if item_station == station and item_metric == metric
            }
            endpoint = endpoints.get((station, metric))
            if endpoint is None:
                observed_endpoints = [
                    record["endpoint"] for record in observed_for_series.values()
                ]
                endpoint = observed_endpoints[0] if observed_endpoints else f"{station}-{metric}"

            intervals: list[dict[str, Any]] = []
            current_start: int | None = None
            for index, tick in enumerate(ticks):
                absent = tick not in observed_for_series
                if absent and current_start is None:
                    current_start = tick
                if not absent and current_start is not None:
                    interval = _make_interval(
                        station,
                        metric,
                        endpoint,
                        current_start,
                        ticks[index - 1],
                        times,
                        timeline["step_seconds"],
                    )
                    intervals.append(interval)
                    current_start = None
            if current_start is not None:
                intervals.append(
                    _make_interval(
                        station,
                        metric,
                        endpoint,
                        current_start,
                        ticks[-1],
                        times,
                        timeline["step_seconds"],
                    )
                )

            series[(station, metric)] = {
                "station_id": station,
                "metric": metric,
                "endpoint": endpoint,
                "observed": observed_for_series,
                "missing_intervals": intervals,
                "observed_count": len(observed_for_series),
                "missing_count": sum(
                    interval["duration_ticks"] for interval in intervals
                ),
            }
            missing_intervals.extend(intervals)

    # Guarantee deterministic interval ordering and globally unique IDs.
    missing_intervals.sort(
        key=lambda interval: (
            chain.index(interval["station_id"]) if interval["station_id"] in chain else 999,
            METRIC_ORDER.index(interval["metric"])
            if interval["metric"] in METRIC_ORDER
            else 999,
            interval["start_tick"],
        )
    )
    duplicates = sorted(
        duplicate_records,
        key=lambda record: (
            chain.index(record["station_id"]) if record["station_id"] in chain else 999,
            METRIC_ORDER.index(record["metric"])
            if record["metric"] in METRIC_ORDER
            else 999,
            record["logical_tick"],
        ),
    )

    return {
        "timeline": timeline,
        "station_chain": chain,
        "station_metrics": station_metrics,
        "endpoints": {
            station: {
                metric: series[(station, metric)]["endpoint"]
                for metric in station_metrics.get(station, [])
            }
            for station in chain
        },
        "series": series,
        "missing_intervals": missing_intervals,
        "duplicates": duplicates,
        "alerts": sorted(
            alerts,
            key=lambda alert: (alert["logical_tick"], alert["event_id"]),
        ),
        "observed": observed,
    }


def _make_interval(
    station: str,
    metric: str,
    endpoint: str,
    start_tick: int,
    end_tick: int,
    times: dict[int, str],
    step_seconds: int,
) -> dict[str, Any]:
    duration = end_tick - start_tick + 1
    return {
        "missing_interval_id": f"MI-{station}-{metric.upper()}-{start_tick:02d}-{end_tick:02d}",
        "station_id": station,
        "metric": metric,
        "endpoint": endpoint,
        "start_tick": start_tick,
        "end_tick": end_tick,
        "start_time": times.get(start_tick),
        "end_time": times.get(end_tick),
        "duration_ticks": duration,
        "duration_seconds": duration * step_seconds,
        "duration_minutes": duration * step_seconds / 60.0,
        "observed_state": "unobserved",
        "representation": "null, not zero",
    }


def measured_value(
    aligned: dict[str, Any], station: str, metric: str, tick: int
) -> dict[str, Any] | None:
    series = aligned["series"].get((station, metric))
    if not series:
        return None
    record = series["observed"].get(tick)
    if record is None:
        return None
    return {
        "station_id": station,
        "metric": metric,
        "endpoint": record["endpoint"],
        "logical_tick": tick,
        "value": record["value"],
        "observed": True,
        "source": "measured",
        "confidence": 1.0,
        "confidence_label": confidence_label(1.0),
        "event_id": record["event_id"],
        "overridden_event_ids": record["overridden_event_ids"],
        "missing_interval_id": None,
    }

