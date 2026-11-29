from __future__ import annotations

import copy
from typing import Any, Iterable

import numpy as np

from .io_utils import stable_json_hash

TIME_EPS = 1e-9


def clone_config(config: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(config)


def config_hash(config: dict[str, Any]) -> str:
    return stable_json_hash(config)


def interval_frames(
    timestamps: np.ndarray,
    start: float,
    end: float,
    total_frames: int | None = None,
) -> list[int]:
    """Frames whose timestamps fall in the half-open interval [start, end)."""
    if end <= start + TIME_EPS:
        return []
    ts = np.asarray(timestamps, dtype=np.float64)
    indices = np.nonzero((ts >= start - TIME_EPS) & (ts < end - TIME_EPS))[0]
    result = [int(index) for index in indices]
    if total_frames is not None:
        result = [index for index in result if 0 <= index < total_frames]
    return result


def frame_range_for_interval(
    timestamps: np.ndarray, start: float, end: float
) -> list[int] | None:
    frames = interval_frames(timestamps, start, end)
    if not frames:
        return None
    return [frames[0], frames[-1]]


def segment_interval(segment: dict[str, Any]) -> tuple[float, float]:
    return float(segment["start"]), float(segment["end"])


def window_interval(segment: dict[str, Any]) -> tuple[float, float]:
    start = float(segment["start"]) + float(segment["window"]["start_offset"])
    end = float(segment["start"]) + float(segment["window"]["end_offset"])
    return start, end


def caption_interval(caption: dict[str, Any], segment: dict[str, Any]) -> tuple[float, float]:
    if "start" in caption and "end" in caption:
        return float(caption["start"]), float(caption["end"])
    start = float(segment["start"]) + float(caption["start_offset"])
    end = float(segment["start"]) + float(caption["end_offset"])
    return start, end


def keyword_interval(keyword: dict[str, Any]) -> tuple[float, float]:
    return float(keyword["start"]), float(keyword["end"])


def get_segment(config: dict[str, Any], segment_id: int) -> dict[str, Any]:
    for segment in config["segments"]:
        if int(segment["id"]) == int(segment_id):
            return segment
    raise KeyError(f"Unknown segment {segment_id}")


def find_segment_at(config: dict[str, Any], timestamp: float) -> dict[str, Any] | None:
    """First matching segment, deterministic when an invalid overlap exists."""
    ordered = sorted(config["segments"], key=lambda item: (float(item["start"]), int(item["id"])))
    for segment in ordered:
        if float(segment["start"]) <= timestamp < float(segment["end"]) - TIME_EPS:
            return segment
    return None


def iter_frame_ranges(ranges: Iterable[list[int]]) -> Iterable[int]:
    for start, end in ranges:
        yield from range(int(start), int(end) + 1)


def diff_configs(
    old: dict[str, Any], new: dict[str, Any], top_keys: tuple[str, ...] = ("segments", "captions", "keywords")
) -> dict[str, Any]:
    changed_segments: list[int] = []
    changed_captions: list[str] = []
    changed_keywords: list[str] = []
    changed_global: list[str] = []

    old_segments = {int(item["id"]): item for item in old.get("segments", [])}
    new_segments = {int(item["id"]): item for item in new.get("segments", [])}
    for segment_id in sorted(set(old_segments) | set(new_segments)):
        if old_segments.get(segment_id) != new_segments.get(segment_id):
            changed_segments.append(segment_id)

    old_captions = {str(item["id"]): item for item in old.get("captions", [])}
    new_captions = {str(item["id"]): item for item in new.get("captions", [])}
    for caption_id in sorted(set(old_captions) | set(new_captions)):
        if old_captions.get(caption_id) != new_captions.get(caption_id):
            changed_captions.append(caption_id)

    old_keywords = {str(item["id"]): item for item in old.get("keywords", [])}
    new_keywords = {str(item["id"]): item for item in new.get("keywords", [])}
    for keyword_id in sorted(set(old_keywords) | set(new_keywords)):
        if old_keywords.get(keyword_id) != new_keywords.get(keyword_id):
            changed_keywords.append(keyword_id)

    for key in sorted(set(old) | set(new)):
        if key in top_keys:
            continue
        if old.get(key) != new.get(key):
            changed_global.append(key)

    return {
        "changed_segments": changed_segments,
        "changed_captions": changed_captions,
        "changed_keywords": changed_keywords,
        "changed_global_keys": changed_global,
        "changed": bool(changed_segments or changed_captions or changed_keywords or changed_global),
    }


def dependency_closure(
    old_config: dict[str, Any],
    new_config: dict[str, Any],
    timestamps: np.ndarray,
    total_frames: int,
) -> dict[str, Any]:
    """Frames whose rendered pixels can change under a config revision."""
    changes = diff_configs(old_config, new_config)
    affected: set[int] = set()
    reasons: dict[int, list[str]] = {}

    def add_frames(frames: Iterable[int], reason: str) -> None:
        for frame in frames:
            if 0 <= int(frame) < total_frames:
                affected.add(int(frame))
                reasons.setdefault(int(frame), [])
                if reason not in reasons[int(frame)]:
                    reasons[int(frame)].append(reason)

    if changes["changed_global_keys"]:
        add_frames(range(total_frames), "global:" + ",".join(changes["changed_global_keys"]))

    old_segments = {int(item["id"]): item for item in old_config.get("segments", [])}
    new_segments = {int(item["id"]): item for item in new_config.get("segments", [])}
    for segment_id in changes["changed_segments"]:
        reason = f"segment:{segment_id}"
        old_segment = old_segments.get(segment_id)
        new_segment = new_segments.get(segment_id)
        boundaries_changed = (
            old_segment is None
            or new_segment is None
            or (
                float(old_segment["start"]),
                float(old_segment["end"]),
            )
            != (
                float(new_segment["start"]),
                float(new_segment["end"]),
            )
        )
        if boundaries_changed:
            if old_segment is not None:
                add_frames(
                    interval_frames(
                        timestamps,
                        *segment_interval(old_segment),
                        total_frames,
                    ),
                    reason,
                )
            if new_segment is not None:
                add_frames(
                    interval_frames(
                        timestamps,
                        *segment_interval(new_segment),
                        total_frames,
                    ),
                    reason,
                )
        elif old_segment is not None and new_segment is not None:
            if old_segment.get("window") != new_segment.get("window"):
                add_frames(
                    interval_frames(timestamps, *window_interval(old_segment), total_frames),
                    reason,
                )
                add_frames(
                    interval_frames(timestamps, *window_interval(new_segment), total_frames),
                    reason,
                )
            else:
                # Unknown segment field may still affect rendering; use the whole segment.
                add_frames(
                    interval_frames(
                        timestamps,
                        *segment_interval(new_segment),
                        total_frames,
                    ),
                    reason,
                )

    old_captions = {str(item["id"]): item for item in old_config.get("captions", [])}
    new_captions = {str(item["id"]): item for item in new_config.get("captions", [])}
    for caption_id in changes["changed_captions"]:
        reason = f"caption:{caption_id}"
        for config, captions in ((old_config, old_captions), (new_config, new_captions)):
            caption = captions.get(caption_id)
            if caption is None:
                continue
            segment = get_segment(config, int(caption["segment_id"]))
            add_frames(interval_frames(timestamps, *caption_interval(caption, segment), total_frames), reason)

    old_keywords = {str(item["id"]): item for item in old_config.get("keywords", [])}
    new_keywords = {str(item["id"]): item for item in new_config.get("keywords", [])}
    for keyword_id in changes["changed_keywords"]:
        reason = f"keyword:{keyword_id}"
        for keywords in (old_keywords, new_keywords):
            keyword = keywords.get(keyword_id)
            if keyword is not None:
                add_frames(interval_frames(timestamps, *keyword_interval(keyword), total_frames), reason)

    touched_segments: set[int] = set(changes["changed_segments"])
    for segment_id, segment in {**old_segments, **new_segments}.items():
        if segment_id in changes["changed_segments"]:
            continue
        old_frames = set()
        new_frames = set()
        if segment_id in old_segments:
            old_frames = set(interval_frames(timestamps, *segment_interval(old_segments[segment_id]), total_frames))
        if segment_id in new_segments:
            new_frames = set(interval_frames(timestamps, *segment_interval(new_segments[segment_id]), total_frames))
        if (old_frames | new_frames) & affected:
            touched_segments.add(segment_id)

    from .io_utils import contiguous_ranges

    return {
        "changes": changes,
        "affected_frames": sorted(affected),
        "affected_ranges": contiguous_ranges(affected),
        "touched_segments": sorted(touched_segments),
        "reasons": {str(key): value for key, value in sorted(reasons.items())},
        "unaffected_frames": sorted(set(range(total_frames)) - affected),
        "unaffected_ranges": contiguous_ranges(set(range(total_frames)) - affected),
    }
