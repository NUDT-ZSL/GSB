from collections import Counter

import numpy as np

from .utils import clamp, safe_div


def _overlapping_steps(start_frame, end_frame, stages):
    steps = []
    for stage in stages:
        if stage["start_frame"] <= end_frame and stage["end_frame"] >= start_frame:
            step_no = stage.get("aligned_step_no")
            if step_no is not None:
                steps.append(int(step_no))
    return sorted(set(steps))


def _merge_review_intervals(intervals, merge_gap):
    if not intervals:
        return []
    intervals = sorted(intervals, key=lambda item: (item["start_frame"], item["end_frame"]))
    merged = [dict(intervals[0])]
    for item in intervals[1:]:
        previous = merged[-1]
        if item["start_frame"] <= previous["end_frame"] + merge_gap + 1:
            previous["end_frame"] = max(previous["end_frame"], item["end_frame"])
            previous["reasons"] = sorted(set(previous["reasons"] + item["reasons"]))
            previous["involved_steps"] = sorted(
                set(previous["involved_steps"] + item["involved_steps"])
            )
            previous["max_alignment_cost"] = max(
                previous["max_alignment_cost"], item["max_alignment_cost"]
            )
            previous["min_tool_visible_ratio"] = min(
                previous["min_tool_visible_ratio"], item["min_tool_visible_ratio"]
            )
            previous["severity"] = max(previous["severity"], item["severity"])
            previous["tool_categories"].update(item["tool_categories"])
        else:
            merged.append(dict(item))
            merged[-1]["tool_categories"] = set(merged[-1]["tool_categories"])
    return merged


def build_review_clips(detection, stages, config):
    review_config = config.get("review", {})
    visibility_threshold = float(review_config.get("tool_visibility_threshold", 0.45))
    min_frames = max(1, int(review_config.get("min_low_visibility_frames", 3)))
    merge_gap = max(0, int(review_config.get("merge_gap_frames", 2)))
    cost_threshold = float(
        review_config.get(
            "alignment_cost_threshold",
            config.get("alignment", {}).get("review_cost_threshold", 0.22),
        )
    )
    frames = detection["frames"]
    fps = float(detection["fps"])
    intervals = []

    run_start = None
    for index, frame in enumerate(frames):
        low = (
            frame.get("dominant_tool") is not None
            and float(frame.get("tool_visible_ratio", 0.0)) < visibility_threshold
        )
        if low and run_start is None:
            run_start = index
        if not low and run_start is not None:
            if index - run_start >= min_frames:
                intervals.append(_occlusion_interval(run_start, index - 1, frames, stages, visibility_threshold))
            run_start = None
    if run_start is not None and len(frames) - run_start >= min_frames:
        intervals.append(_occlusion_interval(run_start, len(frames) - 1, frames, stages, visibility_threshold))

    for stage in stages:
        match = stage.get("alignment", {}).get("match", {})
        cost = float(match.get("total", 0.0))
        if cost > cost_threshold:
            interval = {
                "start_frame": int(stage["start_frame"]),
                "end_frame": int(stage["end_frame"]),
                "reasons": ["阶段对齐代价超过阈值"],
                "involved_steps": sorted(
                    set(
                        _overlapping_steps(stage["start_frame"], stage["end_frame"], stages)
                    )
                ),
                "max_alignment_cost": cost,
                "min_tool_visible_ratio": float(
                    stage.get("tool_visible_ratio_mean", 0.0)
                ),
                "severity": clamp(cost / max(1e-6, cost_threshold)),
                "tool_categories": {stage.get("dominant_tool")},
            }
            intervals.append(interval)

    merged = _merge_review_intervals(intervals, merge_gap)
    clips = []
    for index, item in enumerate(merged):
        start = int(item["start_frame"])
        end = int(item["end_frame"])
        reasons = list(item["reasons"])
        categorical_reasons = [
            value for value in reasons if value and value != "阶段对齐代价超过阈值"
        ]
        if categorical_reasons:
            reason = categorical_reasons[0]
        elif reasons:
            reason = reasons[0]
        else:
            reason = "人工复核"
        categories = sorted(value for value in item.get("tool_categories", set()) if value)
        tool_category = categories[0] if categories else None
        if categories:
            counts = Counter(
                frame.get("dominant_tool")
                for frame in frames[start : end + 1]
                if frame.get("dominant_tool")
            )
            if counts:
                tool_category = max(counts.items(), key=lambda pair: (pair[1], pair[0]))[0]
        clips.append(
            {
                "clip_id": f"R{index + 1:02d}",
                "start_frame": start,
                "end_frame": end,
                "start_time_sec": round(start / fps, 6),
                "end_time_sec": round(end / fps, 6),
                "reason": reason,
                "reasons": reasons,
                "manual_review_required": True,
                "severity": round(float(item["severity"]), 6),
                "tool_category": tool_category,
                "involved_steps": list(item["involved_steps"]),
                "min_tool_visible_ratio": round(float(item["min_tool_visible_ratio"]), 6),
                "max_alignment_cost": round(float(item["max_alignment_cost"]), 6),
            }
        )
    return clips


def _occlusion_interval(start, end, frames, stages, visibility_threshold):
    values = [float(frame["tool_visible_ratio"]) for frame in frames[start : end + 1]]
    minimum = min(values) if values else 0.0
    mean = float(np.mean(values)) if values else 0.0
    involved_steps = _overlapping_steps(start, end, stages)
    costs = [
        float(stage.get("alignment", {}).get("match", {}).get("total", 0.0))
        for stage in stages
        if stage["start_frame"] <= end and stage["end_frame"] >= start
    ]
    severity = clamp(
        max(
            safe_div(visibility_threshold - minimum, max(1e-6, visibility_threshold)),
            safe_div(visibility_threshold - mean, max(1e-6, visibility_threshold)),
        )
    )
    categories = {
        frame.get("dominant_tool")
        for frame in frames[start : end + 1]
        if frame.get("dominant_tool")
    }
    return {
        "start_frame": int(start),
        "end_frame": int(end),
        "reasons": ["工具遮挡严重，可见比例持续偏低"],
        "involved_steps": involved_steps,
        "max_alignment_cost": max(costs) if costs else 0.0,
        "min_tool_visible_ratio": minimum,
        "severity": severity,
        "tool_categories": categories,
    }


def clip_overlaps_interval(clip, start_frame, end_frame):
    return clip["start_frame"] <= end_frame and clip["end_frame"] >= start_frame


def clips_for_interval(clips, start_frame, end_frame, stages=None):
    related = []
    for clip in clips:
        if clip_overlaps_interval(clip, start_frame, end_frame):
            related.append(clip["clip_id"])
    return sorted(set(related))
