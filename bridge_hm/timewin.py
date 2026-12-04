"""Unified-time stable window geometry and event assignment."""

from __future__ import annotations

from typing import Any, Iterable


def build_windows(params: dict[str, Any]) -> list[dict[str, Any]]:
    origin = int(params["origin_ms"])
    duration = int(params["window_duration_ms"])
    interval = int(params["window_start_interval_ms"])
    count = int(params["window_count"])
    windows = []
    for index in range(count):
        start = origin + index * interval
        windows.append(
            {
                "window_id": f"W{index:02d}",
                "index": index,
                "start_ms": start,
                "end_ms": start + duration,
                "duration_ms": duration,
                "relative_start_ms": index * interval,
                "relative_end_ms": index * interval + duration,
            }
        )
    return windows


def locate_half_open_window(
    timestamp_ms: int, windows: Iterable[dict[str, Any]]
) -> dict[str, Any] | None:
    for window in windows:
        if window["start_ms"] <= timestamp_ms < window["end_ms"]:
            return window
    return None


def strict_inside_window(
    timestamp_ms: int, window: dict[str, Any]
) -> bool:
    return window["start_ms"] < timestamp_ms < window["end_ms"]


def boundary_hits(
    timestamp_ms: int, windows: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    hits = []
    for window in windows:
        if timestamp_ms == window["start_ms"]:
            hits.append(
                {
                    "window_id": window["window_id"],
                    "boundary": "start",
                    "boundary_ms": window["start_ms"],
                }
            )
        if timestamp_ms == window["end_ms"]:
            hits.append(
                {
                    "window_id": window["window_id"],
                    "boundary": "end",
                    "boundary_ms": window["end_ms"],
                }
            )
    return hits


def strict_coverage_window(
    timestamp_ms: int, windows: Iterable[dict[str, Any]]
) -> dict[str, Any] | None:
    for window in windows:
        if strict_inside_window(timestamp_ms, window):
            return window
    return None


def interval_crossing_boundaries(
    time_low_ms: int, time_high_ms: int, windows: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    crossings = []
    for window in windows:
        for boundary_name, boundary_ms in (
            ("start", window["start_ms"]),
            ("end", window["end_ms"]),
        ):
            if time_low_ms <= boundary_ms <= time_high_ms:
                crossings.append(
                    {
                        "window_id": window["window_id"],
                        "boundary": boundary_name,
                        "boundary_ms": boundary_ms,
                    }
                )
    return crossings


def interval_overlaps_window(
    time_low_ms: int, time_high_ms: int, window: dict[str, Any]
) -> bool:
    return time_low_ms <= window["end_ms"] and time_high_ms >= window["start_ms"]
