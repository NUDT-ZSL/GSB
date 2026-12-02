"""Health-sample sliding windows, degradation intervals, and loss accounting."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .common import clamp, round_integer


def index_health_samples(
    samples: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    indexed: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for sample in samples:
        edge_id = str(sample["edge_id"])
        indexed[edge_id].append(sample)
    for edge_id in indexed:
        indexed[edge_id].sort(
            key=lambda row: (int(row["time_ms"]), str(row.get("sample_id", "")))
        )
    return dict(indexed)


def _sample_loss_rate(sample: dict[str, Any]) -> float:
    if "loss_rate" in sample:
        return clamp(float(sample["loss_rate"]), 0.0, 1.0)
    if "drop_rate" in sample:
        return clamp(float(sample["drop_rate"]), 0.0, 1.0)
    health = clamp(float(sample.get("health", 1.0)), 0.0, 1.0)
    return clamp(1.0 - health, 0.0, 1.0)


def aggregate_degraded_intervals(
    health_by_edge: dict[str, list[dict[str, Any]]],
    policy: dict[str, Any],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Aggregate sliding windows and merge consecutive low-health windows.

    A window starts at every observed sample time and covers ``window_ms``
    logical milliseconds. A window is degraded when its mean health is strictly
    below ``health_threshold``. Overlapping/touching degraded windows are
    merged into one auditable interval.
    """
    window_ms = max(1, int(policy.get("window_ms", 5000)))
    threshold = float(policy.get("health_threshold", 0.75))
    min_duration = max(0, int(policy.get("min_degraded_duration_ms", 0)))

    intervals_by_edge: dict[str, list[dict[str, Any]]] = {}
    window_records: list[dict[str, Any]] = []

    for edge_id in sorted(health_by_edge):
        samples = health_by_edge[edge_id]
        if not samples:
            intervals_by_edge[edge_id] = []
            continue
        low_windows: list[dict[str, Any]] = []
        for start_index, start_sample in enumerate(samples):
            start = int(start_sample["time_ms"])
            end = start + window_ms
            window_samples = [
                sample
                for sample in samples
                if start <= int(sample["time_ms"]) < end
            ]
            if not window_samples:
                continue
            mean_health = sum(float(sample["health"]) for sample in window_samples) / len(
                window_samples
            )
            mean_loss = sum(_sample_loss_rate(sample) for sample in window_samples) / len(
                window_samples
            )
            degraded = mean_health < threshold
            record = {
                "edge_id": edge_id,
                "window_start_ms": start,
                "window_end_ms": end,
                "sample_count": len(window_samples),
                "mean_health": round(mean_health, 6),
                "mean_loss_rate": round(mean_loss, 6),
                "degraded": degraded,
            }
            window_records.append(record)
            if degraded:
                low_windows.append(
                    {
                        "start_ms": start,
                        "end_ms": end,
                        "mean_health": record["mean_health"],
                        "window_count": 1,
                    }
                )

        merged: list[dict[str, Any]] = []
        for window in sorted(low_windows, key=lambda item: (item["start_ms"], item["end_ms"])):
            if not merged or window["start_ms"] > merged[-1]["end_ms"]:
                merged.append(
                    {
                        "interval_id": f"DEG-{edge_id}-{len(merged) + 1:02d}",
                        "edge_id": edge_id,
                        "start_ms": window["start_ms"],
                        "end_ms": window["end_ms"],
                        "window_count": window["window_count"],
                        "mean_health": window["mean_health"],
                    }
                )
            else:
                current = merged[-1]
                current["end_ms"] = max(current["end_ms"], window["end_ms"])
                current["window_count"] += window["window_count"]
                current["mean_health"] = round(
                    (current["mean_health"] * (current["window_count"] - 1)
                     + window["mean_health"]) / current["window_count"],
                    6,
                )

        filtered = [
            interval
            for interval in merged
            if interval["end_ms"] - interval["start_ms"] >= min_duration
        ]
        for index, interval in enumerate(filtered, start=1):
            interval["interval_id"] = f"DEG-{edge_id}-{index:02d}"
            interval["duration_ms"] = interval["end_ms"] - interval["start_ms"]
        intervals_by_edge[edge_id] = filtered

    return intervals_by_edge, window_records


def overlap_ms(start_a: int, end_a: int, start_b: int, end_b: int) -> int:
    return max(0, min(end_a, end_b) - max(start_a, start_b))


def compute_segment_drops(
    edge_id: str,
    transmission_start_ms: int,
    transmission_end_ms: int,
    payload_bytes: int,
    health_by_edge: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Integrate sample loss rates over the actual transmission interval.

    Samples are treated as piecewise-constant observations with Voronoi-style
    midpoint bins. This keeps the calculation deterministic and works when a
    segment interval is shorter than or offset from the sampling grid.
    """
    duration = max(0, int(transmission_end_ms) - int(transmission_start_ms))
    payload = max(0, int(payload_bytes))
    samples = health_by_edge.get(edge_id, [])
    if duration == 0 or payload == 0 or not samples:
        return {
            "dropped_bytes": 0,
            "weighted_loss_rate": 0.0,
            "integrated_loss_ms": 0.0,
            "bin_count": 0,
        }

    times = [int(sample["time_ms"]) for sample in samples]
    integrated_loss_ms = 0.0
    overlapping_bin_ms = 0.0
    bin_count = 0
    for index, sample in enumerate(samples):
        sample_time = times[index]
        if index == 0:
            left_boundary = sample_time - (times[1] - sample_time) / 2 if len(times) > 1 else sample_time
        else:
            left_boundary = (times[index - 1] + sample_time) / 2
        if index == len(times) - 1:
            right_boundary = sample_time + (sample_time - times[index - 1]) / 2 if len(times) > 1 else sample_time
        else:
            right_boundary = (sample_time + times[index + 1]) / 2
        bin_left = max(float(transmission_start_ms), left_boundary)
        bin_right = min(float(transmission_end_ms), right_boundary)
        overlap = max(0.0, bin_right - bin_left)
        if overlap <= 0:
            continue
        loss_rate = _sample_loss_rate(sample)
        integrated_loss_ms += overlap * loss_rate
        overlapping_bin_ms += overlap
        bin_count += 1

    weighted_loss_rate = integrated_loss_ms / duration if duration else 0.0
    raw_dropped = payload * weighted_loss_rate
    dropped_bytes = min(payload, round_integer(raw_dropped))
    return {
        "dropped_bytes": int(dropped_bytes),
        "weighted_loss_rate": round(weighted_loss_rate, 9),
        "integrated_loss_ms": round(integrated_loss_ms, 6),
        "overlapping_bin_ms": round(overlapping_bin_ms, 6),
        "bin_count": bin_count,
        "raw_dropped_bytes": round(raw_dropped, 6),
    }


def intervals_overlap_request(
    request_start_ms: int,
    request_end_ms: int,
    intervals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result = []
    for interval in intervals:
        overlap = overlap_ms(
            request_start_ms,
            request_end_ms,
            int(interval["start_ms"]),
            int(interval["end_ms"]),
        )
        if overlap > 0:
            item = dict(interval)
            item["overlap_ms"] = overlap
            result.append(item)
    return sorted(result, key=lambda item: (item["start_ms"], item["interval_id"]))
