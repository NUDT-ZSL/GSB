"""Rolling logical-time windows and frame-accurate batch splitting."""

from __future__ import annotations

import math
from typing import Any

from .model import WindowConfig


def build_windows(config: WindowConfig) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    cursor = config.start_time
    index = 0
    while cursor < config.horizon_time:
        end = min(cursor + config.window_size_frames, config.horizon_time)
        windows.append(
            {
                "window_id": f"W{index:02d}",
                "window_index": index,
                "start_time": cursor,
                "end_time": end,
                "window_size_frames": config.window_size_frames,
                "slide_frames": config.slide_frames,
                "is_partial": end - cursor < config.window_size_frames,
            }
        )
        index += 1
        cursor += config.slide_frames
    return windows


def overlap_frame_count(batch: dict[str, Any], window: dict[str, Any]) -> int:
    """Count discrete frame ticks whose half-open frame interval overlaps."""
    batch_start = int(batch["logical_start"])
    batch_end = int(batch["logical_end"])
    return max(
        0,
        min(batch_end, int(window["end_time"])) - max(batch_start, int(window["start_time"])),
    )


def apportion_integer(total: int, weights: list[int]) -> list[int]:
    """Allocate an integer total by weights using largest remainder."""
    if total <= 0:
        return [0 for _ in weights]
    weight_sum = sum(weights)
    if weight_sum <= 0:
        return [total // len(weights)] + [
            total // len(weights) + (1 if index < total % len(weights) else 0)
            for index in range(1, len(weights))
        ] if weights else []

    raw_values = [total * weight / weight_sum for weight in weights]
    allocated = [math.floor(value) for value in raw_values]
    remaining = total - sum(allocated)
    order = sorted(
        range(len(weights)),
        key=lambda index: (-(raw_values[index] - allocated[index]), index),
    )
    for position in range(remaining):
        allocated[order[position % len(order)]] += 1
    return allocated


def split_batch_across_windows(
    batch: dict[str, Any], windows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    segments: list[tuple[dict[str, Any], int]] = []
    for window in windows:
        frame_count = overlap_frame_count(batch, window)
        if frame_count > 0:
            segments.append((window, frame_count))

    if not segments:
        return []

    frame_counts = [count for _, count in segments]
    failed_allocations = apportion_integer(int(batch["failed_frames"]), frame_counts)
    contributions: list[dict[str, Any]] = []
    for (window, frame_count), failed_frames in zip(segments, failed_allocations):
        contributions.append(
            {
                "run_id": None,
                "batch_id": batch["batch_id"],
                "frame_type": batch["frame_type"],
                "frame_type_label": batch.get("frame_type_label") or "",
                "phase_id": batch["phase_id"],
                "window_id": window["window_id"],
                "window_index": window["window_index"],
                "window_start": window["start_time"],
                "window_end": window["end_time"],
                "segment_start": max(int(batch["logical_start"]), int(window["start_time"])),
                "segment_end": min(int(batch["logical_end"]), int(window["end_time"])),
                "attributed_frames": frame_count,
                "attributed_failed_frames": int(failed_frames),
                "attributed_success_frames": frame_count - int(failed_frames),
                "batch_window_failure_rate": (
                    failed_frames / frame_count if frame_count else 0.0
                ),
                "allocation_method": "FRAME_TIME_LARGEST_REMAINDER",
                "batch_record_version": int(batch.get("record_version", 1)),
            }
        )
    return contributions


def compute_window_metrics(
    windows: list[dict[str, Any]],
    contributions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_window: dict[str, list[dict[str, Any]]] = {
        window["window_id"]: [] for window in windows
    }
    for contribution in contributions:
        by_window.setdefault(contribution["window_id"], []).append(contribution)

    rows: list[dict[str, Any]] = []
    for window in windows:
        parts = by_window.get(window["window_id"], [])
        observed_frames = sum(part["attributed_frames"] for part in parts)
        failed_frames = sum(part["attributed_failed_frames"] for part in parts)
        success_frames = observed_frames - failed_frames
        is_empty = observed_frames == 0
        failure_rate = None if is_empty else failed_frames / observed_frames
        sli_value = None if is_empty else success_frames / observed_frames
        rows.append(
            {
                **window,
                "observed_frames": observed_frames,
                "failed_frames": failed_frames,
                "success_frames": success_frames,
                "failure_rate": failure_rate,
                "sli_value": sli_value,
                "is_empty": is_empty,
                "contribution_count": len(parts),
                "status": "EMPTY_WINDOW" if is_empty else "OBSERVED",
            }
        )
    return rows


def coverage_conservation(window_rows: list[dict[str, Any]], batches: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify attributed frame totals and adjacent-window ledger conservation."""
    attributed_total = sum(row["observed_frames"] for row in window_rows)
    batch_total = sum(int(batch["total_frames"]) for batch in batches)
    adjacent_checks: list[dict[str, Any]] = []
    for left, right in zip(window_rows, window_rows[1:]):
        pair_observed = left["observed_frames"] + right["observed_frames"]
        # The exact invariant required by the task is that disjoint adjacent windows
        # partition their union and their attributed counts add to the ledger total
        # observed inside that union. Compute that total from batch frame intervals.
        union_start = left["start_time"]
        union_end = right["end_time"]
        interval_observed = 0
        for batch in batches:
            overlap = max(
                0,
                min(batch["logical_end"], union_end)
                - max(batch["logical_start"], union_start),
            )
            interval_observed += overlap
        adjacent_checks.append(
            {
                "pair": f"{left['window_id']}+{right['window_id']}",
                "union_start": union_start,
                "union_end": union_end,
                "window_coverage_sum": pair_observed,
                "batch_interval_observed": interval_observed,
                "ok": pair_observed == interval_observed,
            }
        )

    return {
        "attributed_total_frames": attributed_total,
        "batch_total_frames": batch_total,
        "batch_coverage_ok": attributed_total == batch_total,
        "adjacent_checks": adjacent_checks,
        "all_adjacent_ok": all(check["ok"] for check in adjacent_checks),
    }
