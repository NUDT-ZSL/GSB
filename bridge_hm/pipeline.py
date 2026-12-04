"""Parsing, time normalization, window accounting, and decision adjudication."""

from __future__ import annotations

from collections import Counter
from typing import Any

from .clock import estimate_all_devices
from .config import SENSOR_TYPES, SENSOR_TYPE_ALIASES
from .timewin import (
    boundary_hits,
    interval_crossing_boundaries,
    interval_overlaps_window,
    locate_half_open_window,
    strict_coverage_window,
)


def canonical_sensor_type(value: Any) -> str:
    if value is None:
        return "unknown"
    text = str(value).strip()
    if text in SENSOR_TYPE_ALIASES:
        return SENSOR_TYPE_ALIASES[text]
    return SENSOR_TYPE_ALIASES.get(text.lower(), text.lower())


def parse_and_normalize_events(events: list[dict[str, Any]]) -> tuple[
    list[dict[str, Any]], list[dict[str, Any]]
]:
    normalized_by_device: dict[str, list[dict[str, Any]]] = {}
    anomalies: list[dict[str, Any]] = []
    max_raw_by_device: dict[str, int] = {}
    max_event_by_device: dict[str, str] = {}

    for index, event in enumerate(events):
        device_id = str(event["device_id"])
        raw_timestamp = int(event["device_timestamp_ms"])
        arrival_seq = int(event.get("arrival_seq", index + 1))
        sensor_type = canonical_sensor_type(event.get("sensor_type"))
        normalized = {
            "event_id": str(event["event_id"]),
            "device_id": device_id,
            "sensor_type": sensor_type,
            "sensor_type_zh": SENSOR_TYPES.get(sensor_type, sensor_type),
            "device_timestamp_ms": raw_timestamp,
            "arrival_seq": arrival_seq,
            "payload": event.get("payload", {}),
            "rtt_ms": event.get("rtt_ms"),
            "anchor_id": event.get("anchor_id"),
            "quality": event.get("quality", "unknown"),
            "duplicate_timestamp": False,
            "duplicate_group_size": 1,
            "timestamp_regression": False,
            "regression_against_event_id": None,
            "canonical_rank": 0,
            "sequence_status": "ordered",
        }
        device_sequence = normalized_by_device.setdefault(device_id, [])
        previous_max = max_raw_by_device.get(device_id)
        if previous_max is not None and raw_timestamp < previous_max:
            normalized["timestamp_regression"] = True
            normalized["regression_against_event_id"] = max_event_by_device.get(device_id)
            anomalies.append(
                {
                    "anomaly_id": f"ANM-REG-{normalized['event_id']}",
                    "anomaly_type": "timestamp_regression",
                    "severity": "pending_correction",
                    "event_id": normalized["event_id"],
                    "device_id": device_id,
                    "arrival_seq": arrival_seq,
                    "raw_timestamp_ms": raw_timestamp,
                    "related_event_ids": normalized["regression_against_event_id"],
                    "detail": "到达序中的设备时钟戳小于该设备此前最大原始时间戳，按到达序标记待校正",
                    "action": "使用时钟偏差映射并纳入修订复核",
                }
            )
        if previous_max is None or raw_timestamp > previous_max:
            max_raw_by_device[device_id] = raw_timestamp
            max_event_by_device[device_id] = normalized["event_id"]
        device_sequence.append(normalized)

    duplicate_groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for sequence in normalized_by_device.values():
        for event in sequence:
            key = (event["device_id"], event["device_timestamp_ms"])
            duplicate_groups.setdefault(key, []).append(event)

    for group in duplicate_groups.values():
        if len(group) < 2:
            continue
        ordered_group = sorted(group, key=lambda item: (item["arrival_seq"], item["event_id"]))
        related_ids = [event["event_id"] for event in ordered_group]
        for event in ordered_group:
            event["duplicate_timestamp"] = True
            event["duplicate_group_size"] = len(ordered_group)
            anomalies.append(
                {
                    "anomaly_id": f"ANM-DUP-{event['event_id']}",
                    "anomaly_type": "duplicate_timestamp",
                    "severity": "retained_arrival_order",
                    "event_id": event["event_id"],
                    "device_id": event["device_id"],
                    "arrival_seq": event["arrival_seq"],
                    "raw_timestamp_ms": event["device_timestamp_ms"],
                    "related_event_ids": ";".join(related_ids),
                    "detail": "同一设备同一原始时间戳存在重复事件，保留各自到达序号",
                    "action": "规范化序列按原始时间戳和到达序号稳定排序",
                }
            )

    normalized_events: list[dict[str, Any]] = []
    for device_id in sorted(normalized_by_device):
        sequence = sorted(
            normalized_by_device[device_id],
            key=lambda event: (
                event["device_timestamp_ms"],
                event["arrival_seq"],
                event["event_id"],
            ),
        )
        for rank, event in enumerate(sequence, start=1):
            event["canonical_rank"] = rank
            if event["timestamp_regression"]:
                event["sequence_status"] = "pending_correction"
            elif event["duplicate_timestamp"]:
                event["sequence_status"] = "duplicate_retained"
            else:
                event["sequence_status"] = "ordered"
            normalized_events.append(event)

    anomalies.sort(key=lambda item: (item["arrival_seq"], item["anomaly_id"]))
    return normalized_events, anomalies


def map_events_to_unified_time(
    normalized_events: list[dict[str, Any]],
    estimates: list[dict[str, Any]],
    bias_overrides: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    estimate_by_device = {estimate["device_id"]: estimate for estimate in estimates}
    if bias_overrides:
        estimate_by_device.update(bias_overrides)

    mapped_events = []
    for event in normalized_events:
        estimate = estimate_by_device[event["device_id"]]
        point_bias = int(estimate["point_bias_ms"])
        uncertainty = int(estimate["uncertainty_half_width_ms"])
        mapped_time = int(event["device_timestamp_ms"]) - point_bias
        mapped = dict(event)
        mapped.update(
            {
                "bias_estimate_id": estimate["bias_estimate_id"],
                "bias_point_ms": point_bias,
                "bias_uncertainty_ms": uncertainty,
                "bias_interval_low_ms": int(estimate["interval_low_ms"]),
                "bias_interval_high_ms": int(estimate["interval_high_ms"]),
                "confidence": estimate["confidence"],
                "bias_source": estimate.get("source", "clock_anchor_estimation"),
                "mapping_formula": "mapped_time_ms = device_timestamp_ms - point_bias_ms",
                "mapped_time_ms": mapped_time,
                "time_low_ms": mapped_time - uncertainty,
                "time_high_ms": mapped_time + uncertainty,
            }
        )
        mapped_events.append(mapped)
    return mapped_events


def annotate_event_window_relations(
    mapped_events: list[dict[str, Any]], windows: list[dict[str, Any]]
) -> None:
    for event in mapped_events:
        mapped_time = int(event["mapped_time_ms"])
        time_low = int(event["time_low_ms"])
        time_high = int(event["time_high_ms"])
        inside_window = strict_coverage_window(mapped_time, windows)
        hits = boundary_hits(mapped_time, windows)
        crossings = interval_crossing_boundaries(time_low, time_high, windows)
        overlaps = [
            window["window_id"]
            for window in windows
            if interval_overlaps_window(time_low, time_high, window)
        ]
        event["coverage_window_id"] = inside_window["window_id"] if inside_window else None
        event["boundary_hits"] = hits
        event["boundary_window_ids"] = sorted({hit["window_id"] for hit in hits})
        event["interval_crossings"] = crossings
        event["interval_crossing_window_ids"] = sorted(
            {crossing["window_id"] for crossing in crossings}
        )
        event["interval_overlap_window_ids"] = overlaps
        if inside_window:
            event["point_relation"] = "strict_interior"
        elif hits:
            event["point_relation"] = "window_boundary"
        else:
            event["point_relation"] = "outside_stable_windows"


def _composition(events: list[dict[str, Any]]) -> dict[str, Any]:
    type_counts = {sensor_type: 0 for sensor_type in SENSOR_TYPES}
    device_counts: Counter[str] = Counter()
    for event in events:
        sensor_type = canonical_sensor_type(event["sensor_type"])
        type_counts[sensor_type] = type_counts.get(sensor_type, 0) + 1
        device_counts[event["device_id"]] += 1
    return {
        "event_count": len(events),
        "type_counts": type_counts,
        "device_counts": dict(sorted(device_counts.items())),
    }


def compute_window_coverage(
    windows: list[dict[str, Any]], mapped_events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    annotate_event_window_relations(mapped_events, windows)
    coverage_rows = []
    for window in windows:
        window_id = window["window_id"]
        covered_events = [
            event for event in mapped_events if event.get("coverage_window_id") == window_id
        ]
        boundary_events = [
            event for event in mapped_events if window_id in event.get("boundary_window_ids", [])
        ]
        crossing_events = [
            event
            for event in mapped_events
            if window_id in event.get("interval_crossing_window_ids", [])
        ]
        overlap_events = [
            event
            for event in mapped_events
            if window_id in event.get("interval_overlap_window_ids", [])
        ]
        composition = _composition(covered_events)
        coverage_rows.append(aggregate_window_coverage(window, mapped_events))
    return coverage_rows


def aggregate_window_coverage(
    window: dict[str, Any], mapped_events: list[dict[str, Any]]
) -> dict[str, Any]:
    window_id = window["window_id"]
    covered_events = [
        event for event in mapped_events if event.get("coverage_window_id") == window_id
    ]
    boundary_events = [
        event for event in mapped_events if window_id in event.get("boundary_window_ids", [])
    ]
    crossing_events = [
        event
        for event in mapped_events
        if window_id in event.get("interval_crossing_window_ids", [])
    ]
    overlap_events = [
        event
        for event in mapped_events
        if window_id in event.get("interval_overlap_window_ids", [])
    ]
    composition = _composition(covered_events)
    ordered_covered = sorted(
        covered_events, key=lambda item: (item["mapped_time_ms"], item["arrival_seq"])
    )
    return {
        "window_id": window_id,
        "index": window["index"],
        "start_ms": window["start_ms"],
        "end_ms": window["end_ms"],
        "duration_ms": window["duration_ms"],
        "covered_event_count": len(covered_events),
        "type_counts": composition["type_counts"],
        "device_counts": composition["device_counts"],
        "high_confidence_covered_count": sum(
            1 for event in covered_events if event["confidence"] == "high"
        ),
        "low_confidence_covered_count": sum(
            1 for event in covered_events if event["confidence"] == "low"
        ),
        "boundary_event_count": len(boundary_events),
        "interval_crossing_event_count": len(
            {event["event_id"] for event in crossing_events}
        ),
        "interval_overlap_event_count": len(
            {event["event_id"] for event in overlap_events}
        ),
        "covered_event_ids": [event["event_id"] for event in ordered_covered],
        "boundary_event_ids": [event["event_id"] for event in boundary_events],
        "interval_crossing_event_ids": sorted(
            {event["event_id"] for event in crossing_events}
        ),
        "covered_events": ordered_covered,
        "boundary_events": boundary_events,
        "crossing_events": crossing_events,
        "overlap_events": overlap_events,
    }


def classify_uncovered_events(
    mapped_events: list[dict[str, Any]], windows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    uncovered = []
    for event in mapped_events:
        crossing_ids = event.get("interval_crossing_window_ids", [])
        boundary_ids = event.get("boundary_window_ids", [])
        if event["confidence"] == "low" and crossing_ids:
            reason = "low_confidence_cross_window"
            detail = "低置信度设备的偏差区间跨越稳定窗口边界，点估计不能作为唯一覆盖依据"
        elif boundary_ids or crossing_ids:
            reason = "boundary_cross_window"
            detail = "事件映射时刻落在窗口起止边界或其不确定区间触及边界，需按边界账目复核"
        elif event.get("coverage_window_id") is None:
            reason = "no_window"
            detail = "事件映射时刻未落入任何严格内部稳定窗口，可能位于窗口外或冷却间隔"
        else:
            continue
        uncovered.append(
            {
                "event_id": event["event_id"],
                "device_id": event["device_id"],
                "sensor_type": event["sensor_type"],
                "sensor_type_zh": event["sensor_type_zh"],
                "arrival_seq": event["arrival_seq"],
                "raw_timestamp_ms": event["device_timestamp_ms"],
                "mapped_time_ms": event["mapped_time_ms"],
                "time_low_ms": event["time_low_ms"],
                "time_high_ms": event["time_high_ms"],
                "confidence": event["confidence"],
                "reason_code": reason,
                "reason_zh": {
                    "no_window": "无窗口",
                    "boundary_cross_window": "边界跨窗",
                    "low_confidence_cross_window": "低置信度跨窗",
                }[reason],
                "detail": detail,
                "coverage_window_id": event.get("coverage_window_id"),
                "boundary_window_ids": boundary_ids,
                "interval_crossing_window_ids": crossing_ids,
                "interval_overlap_window_ids": event.get("interval_overlap_window_ids", []),
                "boundary_hits": event.get("boundary_hits", []),
                "bias_estimate_id": event["bias_estimate_id"],
                "bias_point_ms": event["bias_point_ms"],
                "bias_uncertainty_ms": event["bias_uncertainty_ms"],
                "bias_source": event["bias_source"],
            }
        )
    order = {"no_window": 0, "boundary_cross_window": 1, "low_confidence_cross_window": 2}
    uncovered.sort(
        key=lambda item: (
            order[item["reason_code"]],
            item["mapped_time_ms"],
            item["event_id"],
        )
    )
    return uncovered


def _bias_source_ref(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "device_id": event["device_id"],
        "bias_estimate_id": event["bias_estimate_id"],
        "point_bias_ms": event["bias_point_ms"],
        "uncertainty_half_width_ms": event["bias_uncertainty_ms"],
        "confidence": event["confidence"],
        "source": event["bias_source"],
    }


def evaluate_decisions(
    decisions: list[dict[str, Any]],
    windows: list[dict[str, Any]],
    coverage_by_id: dict[str, dict[str, Any]],
    mapped_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    verdicts = []
    for decision in decisions:
        decision_time = int(decision["decision_time_ms"])
        window = locate_half_open_window(decision_time, windows)
        decision_on_boundary = bool(
            window
            and (
                decision_time == window["start_ms"]
                or decision_time == window["end_ms"]
            )
        )
        if window is None:
            verdicts.append(
                {
                    "decision_id": decision["decision_id"],
                    "replica_group": decision["replica_group"],
                    "action": decision["action"],
                    "decision_time_ms": decision_time,
                    "window_id": None,
                    "decision_on_window_boundary": False,
                    "ruling": "insufficient_evidence",
                    "ruling_zh": "证据不足",
                    "trigger_event_count": 0,
                    "type_composition": {sensor_type: 0 for sensor_type in SENSOR_TYPES},
                    "device_composition": {},
                    "trigger_event_ids": [],
                    "candidate_event_ids": [],
                    "bias_estimate_sources": [],
                    "rationale": "伸缩决策时刻未落入任何稳定窗口，无法按窗口覆盖裁决。",
                    "decision": decision,
                }
            )
            continue

        window_id = window["window_id"]
        coverage = coverage_by_id[window_id]
        reliable_events: list[dict[str, Any]] = []
        provisional_by_id: dict[str, dict[str, Any]] = {}

        for event in coverage["covered_events"]:
            if event["confidence"] == "high" and not event.get(
                "interval_crossing_window_ids"
            ):
                reliable_events.append(event)
            else:
                provisional_by_id[event["event_id"]] = event

        for event in coverage["boundary_events"]:
            provisional_by_id.setdefault(event["event_id"], event)

        for event in mapped_events:
            if window_id in event.get("interval_crossing_window_ids", []):
                provisional_by_id.setdefault(event["event_id"], event)

        if reliable_events:
            ruling = "retain"
            ruling_zh = "保留"
            trigger_events = reliable_events
            rationale = (
                f"窗口 {window_id} 内有 {len(reliable_events)} 个高置信严格内部传感器事件，"
                "满足窗口内有实际事件覆盖的保留条件。"
            )
        elif provisional_by_id:
            ruling = "insufficient_evidence"
            ruling_zh = "证据不足"
            trigger_events = list(provisional_by_id.values())
            reasons = sorted(
                {
                    "低置信度区间跨窗"
                    if event["confidence"] == "low" and event.get("interval_crossing_window_ids")
                    else "边界时刻待裁定"
                    for event in trigger_events
                }
            )
            rationale = (
                f"窗口 {window_id} 没有可直接确认的严格内部事件，但存在 "
                f"{len(trigger_events)} 个边界或低置信跨窗候选（{'、'.join(reasons)}），"
                "不能据此直接保留或回滚。"
            )
        else:
            ruling = "rollback"
            ruling_zh = "回滚"
            trigger_events = []
            rationale = (
                f"窗口 {window_id} 的严格内部事件计数为 0，且没有边界或不确定区间候选；"
                "按策略应回滚当前伸缩决策并重新审查。"
            )

        composition = _composition(trigger_events)
        bias_sources = []
        seen_sources = set()
        for event in trigger_events:
            source_ref = _bias_source_ref(event)
            source_key = (
                source_ref["device_id"],
                source_ref["bias_estimate_id"],
                source_ref["point_bias_ms"],
                source_ref["source"],
            )
            if source_key not in seen_sources:
                seen_sources.add(source_key)
                bias_sources.append(source_ref)

        verdicts.append(
            {
                "decision_id": decision["decision_id"],
                "replica_group": decision["replica_group"],
                "action": decision["action"],
                "decision_time_ms": decision_time,
                "window_id": window_id,
                "window_start_ms": window["start_ms"],
                "window_end_ms": window["end_ms"],
                "decision_on_window_boundary": decision_on_boundary,
                "ruling": ruling,
                "ruling_zh": ruling_zh,
                "trigger_event_count": composition["event_count"],
                "type_composition": composition["type_counts"],
                "device_composition": composition["device_counts"],
                "trigger_event_ids": [event["event_id"] for event in trigger_events],
                "candidate_event_ids": sorted(provisional_by_id.keys()),
                "bias_estimate_sources": bias_sources,
                "rationale": rationale,
                "decision": decision,
            }
        )
    return verdicts


def analyze_dataset(
    dataset: dict[str, Any],
    bias_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    normalized_events, anomalies = parse_and_normalize_events(dataset["events"])
    estimates = estimate_all_devices(
        dataset["devices"], dataset["anchors"], dataset["params"]
    )
    mapped_events = map_events_to_unified_time(
        normalized_events, estimates, bias_overrides
    )
    coverage = compute_window_coverage(dataset["windows"], mapped_events)
    coverage_by_id = {row["window_id"]: row for row in coverage}
    uncovered = classify_uncovered_events(mapped_events, dataset["windows"])
    verdicts = evaluate_decisions(
        dataset["decisions"], dataset["windows"], coverage_by_id, mapped_events
    )

    ruling_counts = Counter(verdict["ruling"] for verdict in verdicts)
    anomaly_counts = Counter(anomaly["anomaly_type"] for anomaly in anomalies)
    uncovered_counts = Counter(item["reason_code"] for item in uncovered)
    return {
        "normalized_events": normalized_events,
        "mapped_events": mapped_events,
        "anomalies": anomalies,
        "estimates": estimates,
        "coverage": coverage,
        "coverage_by_id": coverage_by_id,
        "uncovered": uncovered,
        "verdicts": verdicts,
        "summary": {
            "event_count": len(mapped_events),
            "anomaly_count": len(anomalies),
            "duplicate_timestamp_anomaly_count": anomaly_counts.get("duplicate_timestamp", 0),
            "timestamp_regression_anomaly_count": anomaly_counts.get(
                "timestamp_regression", 0
            ),
            "window_count": len(coverage),
            "decision_count": len(verdicts),
            "ruling_counts": dict(sorted(ruling_counts.items())),
            "uncovered_count": len(uncovered),
            "uncovered_reason_counts": dict(sorted(uncovered_counts.items())),
            "high_confidence_device_count": sum(
                1 for estimate in estimates if estimate["confidence"] == "high"
            ),
            "low_confidence_device_count": sum(
                1 for estimate in estimates if estimate["confidence"] == "low"
            ),
        },
    }
