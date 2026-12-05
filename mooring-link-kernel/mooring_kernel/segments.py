"""Tide/rope operational segment construction."""

from __future__ import annotations
from typing import Any

from .config import segment_rule_for
from .timeutils import cycle_logical_time


EVENT_STATE = {
    "release": "released",
    "tighten": "tightened",
}


def classify_tide_height(height: float | None, bands: list[dict[str, Any]]) -> str:
    if height is None:
        return "unknown"
    ordered = sorted(bands, key=lambda band: float(band.get("min_height_m", -1e9)))
    for band in ordered:
        minimum = band.get("min_height_m")
        maximum = band.get("max_height_m")
        if minimum is not None and height < float(minimum):
            continue
        if maximum is not None and height > float(maximum):
            continue
        return str(band["name"])
    for band in bands:
        if "max_height_m" in band and height <= float(band["max_height_m"]):
            return str(band["name"])
        if "min_height_m" in band and height >= float(band["min_height_m"]):
            return str(band["name"])
    return "unknown"


def build_segments_for_link(
    link_id: str,
    cycle_count: int,
    tide_records: list[dict[str, Any]],
    event_records: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    gen = config["generator"]
    start_time = gen["start_time"]
    period_seconds = int(gen["cycle_period_seconds"])

    tide_by_cycle: dict[int, float] = {}
    for record in tide_records:
        if record.get("link_id") != link_id:
            continue
        tide_by_cycle[int(record["cycle_index"])] = float(record["tide_height_m"])

    events_by_cycle: dict[int, list[dict[str, Any]]] = {}
    for event in event_records:
        if event.get("link_id") != link_id:
            continue
        events_by_cycle.setdefault(int(event["cycle_index"]), []).append(event)
    for events in events_by_cycle.values():
        events.sort(key=lambda item: (int(item.get("source_seq", 0)), str(item.get("record_id", ""))))

    rope_state_by_cycle: dict[int, str] = {}
    tide_band_by_cycle: dict[int, str] = {}
    current_rope_state = "secured"
    for cycle_index in range(1, cycle_count + 1):
        for event in events_by_cycle.get(cycle_index, []):
            current_rope_state = EVENT_STATE.get(str(event["event_type"]), current_rope_state)
        rope_state_by_cycle[cycle_index] = current_rope_state
        tide_band_by_cycle[cycle_index] = classify_tide_height(
            tide_by_cycle.get(cycle_index), config["tide"]["bands"]
        )

    boundaries = [1]
    for cycle_index in range(2, cycle_count + 1):
        if (
            rope_state_by_cycle[cycle_index] != rope_state_by_cycle[cycle_index - 1]
            or tide_band_by_cycle[cycle_index] != tide_band_by_cycle[cycle_index - 1]
        ):
            boundaries.append(cycle_index)
    boundaries.append(cycle_count + 1)

    link_code = link_id.split("-")[-1]
    segments: list[dict[str, Any]] = []
    for segment_index in range(len(boundaries) - 1):
        start_cycle = boundaries[segment_index]
        end_cycle = boundaries[segment_index + 1] - 1
        rope_state = rope_state_by_cycle[start_cycle]
        tide_band = tide_band_by_cycle[start_cycle]
        segment_key = f"{rope_state}__{tide_band}"
        rule = segment_rule_for(config, segment_key)
        segments.append(
            {
                "segment_id": f"SEG-{link_code}-{segment_index + 1:03d}",
                "link_id": link_id,
                "segment_index": segment_index + 1,
                "start_cycle_index": start_cycle,
                "end_cycle_index": end_cycle,
                "start_cycle_id": f"C{start_cycle:04d}",
                "end_cycle_id": f"C{end_cycle:04d}",
                "start_logical_time": cycle_logical_time(start_time, start_cycle, period_seconds),
                "end_logical_time": cycle_logical_time(start_time, end_cycle, period_seconds),
                "rope_state": rope_state,
                "tide_band": tide_band,
                "tide_height_at_start_m": tide_by_cycle.get(start_cycle),
                "segment_key": segment_key,
                "label": rule.get("label", segment_key),
                "threshold_scale": float(rule.get("threshold_scale", 1.0)),
                "risk_weight": float(rule.get("risk_weight", 0.5)),
                "recurrence_key": segment_key,
                "boundary_reasons": [],
            }
        )

    for segment in segments:
        reasons = []
        start = segment["start_cycle_index"]
        if start == 1:
            reasons.append("时间轴起点")
        else:
            previous = segments[segment["segment_index"] - 2] if segment["segment_index"] > 1 else None
            if previous and previous["rope_state"] != segment["rope_state"]:
                reasons.append(f"缆绳状态在 C{start:04d} 变更为 {segment['rope_state']}")
            if previous and previous["tide_band"] != segment["tide_band"]:
                reasons.append(f"潮位带在 C{start:04d} 变更为 {segment['tide_band']}")
        segment["boundary_reasons"] = reasons

    annotate_recurrence(segments, config)
    return segments


def annotate_recurrence(segments: list[dict[str, Any]], config: dict[str, Any]) -> None:
    link_counts: dict[tuple[str, str], int] = {}
    port_counts: dict[str, int] = {}
    for segment in segments:
        link_key = (segment["link_id"], segment["recurrence_key"])
        link_counts[link_key] = link_counts.get(link_key, 0) + 1
        port_counts[segment["recurrence_key"]] = port_counts.get(segment["recurrence_key"], 0) + 1
    recurring_keys = set(config.get("tide", {}).get("recurring_keys", []))
    for segment in segments:
        segment["same_link_occurrence_count"] = link_counts[
            (segment["link_id"], segment["recurrence_key"])
        ]
        segment["port_occurrence_count"] = port_counts[segment["recurrence_key"]]
        segment["periodic_pattern_expected"] = segment["recurrence_key"] in recurring_keys


def build_all_segments(
    cycles_by_link: dict[str, list[dict[str, Any]]],
    tide_validation: dict[str, Any],
    event_validation: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    cycle_count = int(config["generator"]["cycle_count"])
    tide_records = tide_validation["valid_records"]
    event_records = event_validation["valid_records"]
    return {
        link_id: build_segments_for_link(
            link_id, cycle_count, tide_records, event_records, config
        )
        for link_id in sorted(cycles_by_link)
    }


def find_segment(segments: list[dict[str, Any]], cycle_index: int) -> dict[str, Any] | None:
    for segment in segments:
        if segment["start_cycle_index"] <= cycle_index <= segment["end_cycle_index"]:
            return segment
    return None
