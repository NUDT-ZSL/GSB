from __future__ import annotations

from typing import Any

import numpy as np

from .config import (
    TIME_EPS,
    caption_interval,
    frame_range_for_interval,
    get_segment,
    interval_frames,
    keyword_interval,
    window_interval,
)
from .render import window_geometry


def _time_intersection(
    first: tuple[float, float], second: tuple[float, float]
) -> tuple[float, float] | None:
    start = max(float(first[0]), float(second[0]))
    end = min(float(first[1]), float(second[1]))
    if end <= start + TIME_EPS:
        return None
    return start, end


def _frames_for_interval(
    timestamps: np.ndarray, interval: tuple[float, float] | list[float] | None
) -> list[int]:
    if interval is None:
        return []
    return interval_frames(timestamps, float(interval[0]), float(interval[1]))


def _frame_details(timestamps: np.ndarray, interval: tuple[float, float] | None) -> dict[str, Any]:
    frames = _frames_for_interval(timestamps, interval)
    return {
        "frame_range": [frames[0], frames[-1]] if frames else None,
        "frame_count": len(frames),
        "frame_indices": frames,
    }


def _issue(
    code: str,
    severity: str,
    message: str,
    timestamps: np.ndarray,
    segment_ids: list[int] | None = None,
    interval: tuple[float, float] | None = None,
) -> dict[str, Any]:
    details = _frame_details(timestamps, interval)
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "segment_ids": segment_ids or [],
        "time_interval": list(interval) if interval is not None else None,
        **details,
    }


def validate_config(config: dict[str, Any], timestamps: np.ndarray) -> dict[str, Any]:
    duration = float(config.get("duration", float(timestamps[-1]) + 1.0 / float(config["fps"])))
    frame_count = len(timestamps)
    issues: list[dict[str, Any]] = []
    segment_overlaps: list[dict[str, Any]] = []
    subtitle_checks: list[dict[str, Any]] = []
    keyword_checks: list[dict[str, Any]] = []

    segments = config["segments"]
    seen_ids: set[int] = set()
    for segment in segments:
        segment_id = int(segment["id"])
        if segment_id in seen_ids:
            issues.append(
                _issue(
                    "duplicate_segment_id",
                    "error",
                    f"segment id {segment_id} is duplicated",
                    timestamps,
                    [segment_id],
                )
            )
        seen_ids.add(segment_id)
        start, end = float(segment["start"]), float(segment["end"])
        if end <= start + TIME_EPS:
            issues.append(
                _issue(
                    "segment_empty_interval",
                    "error",
                    f"segment {segment_id} has a non-positive interval",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )
        if start < -TIME_EPS or end > duration + TIME_EPS:
            issues.append(
                _issue(
                    "segment_out_of_video",
                    "error",
                    f"segment {segment_id} exceeds the video duration",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )
        if not _frames_for_interval(timestamps, (start, end)):
            issues.append(
                _issue(
                    "segment_without_frames",
                    "error",
                    f"segment {segment_id} contains no frame timestamps",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )

    ordered_segments = sorted(
        segments, key=lambda item: (float(item["start"]), int(item["id"]))
    )
    for index, left in enumerate(ordered_segments):
        for right in ordered_segments[index + 1 :]:
            left_interval = (float(left["start"]), float(left["end"]))
            right_interval = (float(right["start"]), float(right["end"]))
            overlap = _time_intersection(left_interval, right_interval)
            if overlap is not None:
                overlap_details = _frame_details(timestamps, overlap)
                item = {
                    "segment_ids": [int(left["id"]), int(right["id"])],
                    "time_interval": list(overlap),
                    **overlap_details,
                }
                segment_overlaps.append(item)
                issues.append(
                    _issue(
                        "segment_overlap",
                        "error",
                        f"segments {int(left['id'])} and {int(right['id'])} overlap",
                        timestamps,
                        [int(left["id"]), int(right["id"])],
                        overlap,
                    )
                )

    for segment in segments:
        segment_id = int(segment["id"])
        start, end = float(segment["start"]), float(segment["end"])
        window_start, window_end = window_interval(segment)
        if window_start < start - TIME_EPS or window_end > end + TIME_EPS or window_end <= window_start:
            issues.append(
                _issue(
                    "window_out_of_segment",
                    "error",
                    f"segment {segment_id} sign window time is outside the segment",
                    timestamps,
                    [segment_id],
                    (window_start, window_end),
                )
            )
        if not _frames_for_interval(timestamps, (window_start, window_end)):
            issues.append(
                _issue(
                    "window_without_frames",
                    "warning",
                    f"segment {segment_id} sign window has no frame timestamps",
                    timestamps,
                    [segment_id],
                    (window_start, window_end),
                )
            )
        geometry = window_geometry(config, segment)
        if not geometry["within_frame"]:
            issues.append(
                _issue(
                    "window_out_of_frame",
                    "error",
                    f"segment {segment_id} sign window cannot fit in the frame",
                    timestamps,
                    [segment_id],
                    (window_start, window_end),
                )
            )

    segment_by_id = {int(item["id"]): item for item in segments}
    for caption in config["captions"]:
        caption_id = str(caption["id"])
        segment_id = int(caption["segment_id"])
        segment = segment_by_id.get(segment_id)
        if segment is None:
            issues.append(
                _issue(
                    "caption_unknown_segment",
                    "error",
                    f"caption {caption_id} references unknown segment {segment_id}",
                    timestamps,
                    [segment_id],
                )
            )
            continue
        caption_start, caption_end = caption_interval(caption, segment)
        segment_start, segment_end = float(segment["start"]), float(segment["end"])
        window_start, window_end = window_interval(segment)
        window_overlap = _time_intersection(
            (caption_start, caption_end), (window_start, window_end)
        )
        keyword_overlaps = []
        for keyword in config["keywords"]:
            if int(keyword.get("segment_id", -1)) != segment_id:
                continue
            common = _time_intersection(
                (caption_start, caption_end), keyword_interval(keyword)
            )
            if common is not None:
                keyword_overlaps.append(
                    {
                        "keyword_id": str(keyword["id"]),
                        "time_interval": list(common),
                        "seconds": common[1] - common[0],
                    }
                )
        window_seconds = (
            0.0 if window_overlap is None else window_overlap[1] - window_overlap[0]
        )
        keyword_seconds = sum(item["seconds"] for item in keyword_overlaps)
        within_segment = (
            caption_start >= segment_start - TIME_EPS
            and caption_end <= segment_end + TIME_EPS
            and caption_end > caption_start
        )
        relation_ok = within_segment and window_seconds > 0.0 and keyword_seconds > 0.0
        subtitle_checks.append(
            {
                "caption_id": caption_id,
                "segment_id": segment_id,
                "text": caption["text"],
                "caption_interval": [caption_start, caption_end],
                "frame_range": frame_range_for_interval(
                    timestamps, caption_start, caption_end
                ),
                "within_segment": within_segment,
                "sign_window_overlap_seconds": window_seconds,
                "keyword_overlap_seconds": keyword_seconds,
                "keyword_overlaps": keyword_overlaps,
                "relation_ok": relation_ok,
            }
        )
        if not within_segment:
            issues.append(
                _issue(
                    "caption_out_of_segment",
                    "error",
                    f"caption {caption_id} is outside segment {segment_id}",
                    timestamps,
                    [segment_id],
                    (caption_start, caption_end),
                )
            )
        if window_seconds <= 0.0:
            issues.append(
                _issue(
                    "caption_without_sign_window",
                    "warning",
                    f"caption {caption_id} has no temporal overlap with its sign window",
                    timestamps,
                    [segment_id],
                    (caption_start, caption_end),
                )
            )
        if keyword_seconds <= 0.0:
            issues.append(
                _issue(
                    "caption_without_keyword",
                    "warning",
                    f"caption {caption_id} has no active keyword highlight",
                    timestamps,
                    [segment_id],
                    (caption_start, caption_end),
                )
            )

    captions = config["captions"]
    for index, left in enumerate(captions):
        left_segment = segment_by_id.get(int(left["segment_id"]))
        if left_segment is None:
            continue
        left_interval = caption_interval(left, left_segment)
        for right in captions[index + 1 :]:
            if int(right["segment_id"]) != int(left["segment_id"]):
                continue
            right_segment = segment_by_id.get(int(right["segment_id"]))
            if right_segment is None:
                continue
            common = _time_intersection(
                left_interval, caption_interval(right, right_segment)
            )
            if common is not None:
                issues.append(
                    _issue(
                        "caption_overlap",
                        "error",
                        f"captions {left['id']} and {right['id']} overlap in segment {left['segment_id']}",
                        timestamps,
                        [int(left["segment_id"])],
                        common,
                    )
                )

    frame_width = int(config["width"])
    frame_height = int(config["height"])
    for keyword in config["keywords"]:
        keyword_id = str(keyword["id"])
        segment_id = int(keyword.get("segment_id", -1))
        segment = segment_by_id.get(segment_id)
        start, end = keyword_interval(keyword)
        x, y, width, height = [int(value) for value in keyword["rect"]]
        keyword_inside_frame = (
            x >= 0
            and y >= 0
            and width > 0
            and height > 0
            and x + width <= frame_width
            and y + height <= frame_height
        )
        within_segment = False
        if segment is not None:
            within_segment = (
                start >= float(segment["start"]) - TIME_EPS
                and end <= float(segment["end"]) + TIME_EPS
            )
        if segment is None:
            issues.append(
                _issue(
                    "keyword_unknown_segment",
                    "error",
                    f"keyword {keyword_id} references unknown segment {segment_id}",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )
        elif not within_segment:
            issues.append(
                _issue(
                    "keyword_out_of_segment",
                    "error",
                    f"keyword {keyword_id} time is outside segment {segment_id}",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )
        if not keyword_inside_frame:
            issues.append(
                _issue(
                    "keyword_rect_out_of_frame",
                    "error",
                    f"keyword {keyword_id} rectangle exceeds the frame",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )
        if not _frames_for_interval(timestamps, (start, end)):
            issues.append(
                _issue(
                    "keyword_without_frames",
                    "error",
                    f"keyword {keyword_id} contains no frame timestamps",
                    timestamps,
                    [segment_id],
                    (start, end),
                )
            )
        keyword_checks.append(
            {
                "keyword_id": keyword_id,
                "segment_id": segment_id,
                "time_interval": [start, end],
                "frame_range": frame_range_for_interval(timestamps, start, end),
                "rect": [x, y, width, height],
                "inside_frame": keyword_inside_frame,
                "within_segment": within_segment,
            }
        )

    segment_reports = []
    for segment in segments:
        indices = interval_frames(
            timestamps, float(segment["start"]), float(segment["end"])
        )
        segment_reports.append(
            {
                "segment_id": int(segment["id"]),
                "interval": [float(segment["start"]), float(segment["end"])],
                "frame_range": [indices[0], indices[-1]] if indices else None,
                "frame_count": len(indices),
                "window_interval": list(window_interval(segment)),
            }
        )

    error_count = sum(1 for issue in issues if issue["severity"] == "error")
    warning_count = sum(1 for issue in issues if issue["severity"] == "warning")
    return {
        "ok": error_count == 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "issues": issues,
        "segment_overlap_issues": segment_overlaps,
        "subtitle_checks": subtitle_checks,
        "keyword_checks": keyword_checks,
        "segments": segment_reports,
        "frame_count": frame_count,
        "duration": duration,
    }


def _rect_intersection(
    first: list[int] | tuple[int, int, int, int],
    second: list[int] | tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    ax, ay, aw, ah = [int(value) for value in first]
    bx, by, bw, bh = [int(value) for value in second]
    x0 = max(ax, bx)
    y0 = max(ay, by)
    x1 = min(ax + aw, bx + bw)
    y1 = min(ay + ah, by + bh)
    return x0, y0, max(0, x1 - x0), max(0, y1 - y0)


def keyword_window_conflicts(
    config: dict[str, Any],
    timestamps: np.ndarray,
) -> dict[str, Any]:
    conflict_items = []
    evaluations = []
    for keyword in config["keywords"]:
        keyword_id = str(keyword["id"])
        keyword_interval_value = keyword_interval(keyword)
        keyword_rect = [int(value) for value in keyword["rect"]]
        keyword_area = int(keyword_rect[2] * keyword_rect[3])
        if keyword_area <= 0:
            continue
        for segment in config["segments"]:
            segment_id = int(segment["id"])
            window_start, window_end = window_interval(segment)
            common = _time_intersection(
                keyword_interval_value, (window_start, window_end)
            )
            if common is None:
                continue
            frames = interval_frames(timestamps, common[0], common[1])
            if not frames:
                continue
            geometry = window_geometry(config, segment)
            overlap_rect = _rect_intersection(keyword_rect, geometry["bounds"])
            overlap_area = int(overlap_rect[2] * overlap_rect[3])
            fraction = float(overlap_area / keyword_area)
            evaluation = {
                "keyword_id": keyword_id,
                "segment_id": segment_id,
                "keyword_time_interval": list(keyword_interval_value),
                "window_time_interval": [window_start, window_end],
                "time_interval": list(common),
                "frame_range": [frames[0], frames[-1]],
                "frame_count": len(frames),
                "keyword_rect": keyword_rect,
                "keyword_area_px": keyword_area,
                "window_bounds": geometry["bounds"],
                "overlap_rect": list(overlap_rect),
                "overlap_area_px": overlap_area,
                "overlap_fraction_of_keyword": fraction,
            }
            evaluations.append(evaluation)
            if fraction > 0.0:
                conflict_items.append(
                    {
                        **evaluation,
                        "paragraph": segment_id,
                        "conflict": True,
                    }
                )
    conflict_items.sort(
        key=lambda item: (
            -item["overlap_fraction_of_keyword"],
            item["keyword_id"],
            item["segment_id"],
        )
    )
    return {
        "definition": (
            "intersection(keyword_rect, clipped_window_bounds) area divided by "
            "the configured keyword rectangle area"
        ),
        "conflict_count": len(conflict_items),
        "conflicts": conflict_items,
        "evaluated_temporal_window_pairs": evaluations,
    }
