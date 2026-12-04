from collections import Counter

import numpy as np

from .utils import clamp, percentile, safe_div


def _frame_key(frame):
    return (
        frame.get("dominant_tool"),
        bool(frame.get("hand_present")),
        int(frame.get("contact_level", 0)),
    )


def _key_similarity(first, second):
    if not first or not second:
        return 0.0
    tool = 0.0 if first[0] == second[0] else 1.0
    hand = 0.0 if first[1] == second[1] else 1.0
    contact = abs(first[2] - second[2]) / 2.0
    return 0.45 * tool + 0.25 * hand + 0.30 * contact


def _boundary_score(frames, boundary_index, fps):
    if boundary_index <= 0 or boundary_index >= len(frames):
        return 0.0, {}
    before = frames[max(0, boundary_index - 2) : boundary_index]
    after = frames[boundary_index : min(len(frames), boundary_index + 2)]
    if not before or not after:
        return 0.0, {}
    first_key = _frame_key(before[-1])
    second_key = _frame_key(after[0])
    state_score = _key_similarity(first_key, second_key)
    contact_change = abs(
        float(np.mean([item["tool_workpiece_contact"] for item in before]))
        - float(np.mean([item["tool_workpiece_contact"] for item in after]))
    )
    visibility_change = abs(
        float(np.mean([item["tool_visible_ratio"] for item in before]))
        - float(np.mean([item["tool_visible_ratio"] for item in after]))
    )
    interaction_change = abs(
        float(np.mean([item["interaction_strength"] for item in before]))
        - float(np.mean([item["interaction_strength"] for item in after]))
    )
    area_change = abs(
        float(np.median([item.get("interaction_area", 0.0) for item in before]))
        - float(np.median([item.get("interaction_area", 0.0) for item in after]))
    )
    area_denominator = max(
        1.0,
        float(np.median([item.get("interaction_area", 0.0) for item in before]))
        + float(np.median([item.get("interaction_area", 0.0) for item in after])),
    )
    area_change_ratio = area_change / area_denominator
    score = clamp(
        0.50 * state_score
        + 0.16 * contact_change
        + 0.12 * interaction_change
        + 0.10 * visibility_change
        + 0.12 * area_change_ratio
    )
    return score, {
        "state_change": round(state_score, 6),
        "contact_change": round(contact_change, 6),
        "interaction_change": round(interaction_change, 6),
        "visibility_change": round(visibility_change, 6),
        "area_change_ratio": round(area_change_ratio, 6),
    }


def _area_change_candidates(
    frames, window, threshold, min_stage_frames, service_gap
):
    if len(frames) < window * 2 + 1:
        return []
    scores = []
    for index in range(1, len(frames)):
        before = frames[max(0, index - window) : index]
        after = frames[index : min(len(frames), index + window)]
        if not before or not after:
            scores.append(0.0)
            continue
        before_area = float(np.median([item.get("interaction_area", 0.0) for item in before]))
        after_area = float(np.median([item.get("interaction_area", 0.0) for item in after]))
        denominator = max(1.0, before_area + after_area)
        scores.append(abs(after_area - before_area) / denominator)
    candidates = []
    for index, score in enumerate(scores):
        if score < threshold:
            continue
        previous_score = scores[index - 1] if index > 0 else -1.0
        next_score = scores[index + 1] if index + 1 < len(scores) else -1.0
        if score < previous_score or score < next_score:
            continue
        if index < min_stage_frames:
            continue
        if candidates and index - candidates[-1] < service_gap:
            if score > scores[candidates[-1]]:
                candidates[-1] = index
            continue
        candidates.append(index)
    return candidates


def _detect_start_indices(
    frames, confirm_frames, min_stage_frames, area_candidates=None, service_gap=3
):
    if not frames:
        return []
    starts = [0]
    current_key = _frame_key(frames[0])
    current_start = 0
    candidate_key = None
    candidate_start = None
    candidate_run = 0

    for index in range(1, len(frames)):
        key = _frame_key(frames[index])
        if key == current_key:
            candidate_key = None
            candidate_start = None
            candidate_run = 0
            continue

        if candidate_key == key:
            candidate_run += 1
        else:
            candidate_key = key
            candidate_start = index
            candidate_run = 1

        if candidate_run >= confirm_frames:
            proposed = candidate_start
            # Very short runs are treated as jitter and do not split a stage.
            if proposed - current_start >= min_stage_frames:
                starts.append(proposed)
                current_key = candidate_key
                current_start = proposed
            candidate_key = None
            candidate_start = None
            candidate_run = 0

    # If a state persisted but the preceding stage was too short, accept the
    # persisted state once its accumulated duration is long enough.
    if candidate_key is not None and candidate_start is not None:
        if len(frames) - candidate_start >= min_stage_frames and candidate_start - current_start >= 1:
            starts.append(candidate_start)

    if starts and starts[0] != 0:
        starts.insert(0, 0)
    for candidate in area_candidates or []:
        if candidate == 0:
            continue
        if any(abs(candidate - start) <= service_gap for start in starts):
            continue
        if candidate - starts[-1] >= min_stage_frames:
            starts.append(candidate)
    return sorted(set(starts))


def _majority_key(frames):
    keys = [_frame_key(frame) for frame in frames]
    if not keys:
        return None
    counts = Counter(keys)
    return list(max(counts.items(), key=lambda item: (item[1], item[0]))[0])


def _summarise_stage(frames, stage_index, start, end, boundary_score, fps):
    items = frames[start : end + 1]
    keys = [_frame_key(item) for item in items]
    majority = _majority_key(items)
    stability = safe_div(sum(1 for key in keys if key == majority), len(keys), 1.0)
    tool_visibility = [float(item["tool_visible_ratio"]) for item in items]
    contacts = [float(item["tool_workpiece_contact"]) for item in items]
    interactions = [float(item["interaction_strength"]) for item in items]
    interaction_areas = [float(item.get("interaction_area", 0.0)) for item in items]
    hand_areas = [
        float(region["area_pixels"])
        for item in items
        for region in item["regions"]
        if region["category"] == "hand"
    ]
    hist_matches = [
        float(region["histogram_match"])
        for item in items
        for region in item["regions"]
        if region["category"] == "tool" and region.get("tool_category") == item.get("dominant_tool")
    ]
    workpiece_visible = [
        float(region["visible_ratio"])
        for item in items
        for region in item["regions"]
        if region["category"] == "workpiece"
    ]
    low_visibility_ratio = safe_div(
        sum(1 for item in items if item.get("tool_occluded")), len(items), 1.0
    )
    contact_level = int(majority[2])
    summary = {
        "stage_index": stage_index,
        "frame_count": len(items),
        "dominant_tool": majority[0],
        "hand_present_ratio": round(
            safe_div(sum(1 for item in items if item.get("hand_present")), len(items)), 6
        ),
        "contact_level": contact_level,
        "contact_ratio_mean": round(float(np.mean(contacts)), 6),
        "contact_ratio_median": round(float(np.median(contacts)), 6),
        "interaction_strength_mean": round(float(np.mean(interactions)), 6),
        "interaction_area_mean": round(float(np.mean(interaction_areas)), 6),
        "tool_visible_ratio_mean": round(float(np.mean(tool_visibility)), 6),
        "tool_visible_ratio_min": round(float(np.min(tool_visibility)), 6),
        "tool_visible_ratio_p10": round(percentile(tool_visibility, 10), 6),
        "workpiece_visible_ratio_mean": round(
            float(np.mean(workpiece_visible)) if workpiece_visible else 0.0, 6
        ),
        "hand_area_mean": round(float(np.mean(hand_areas)) if hand_areas else 0.0, 6),
        "histogram_match_mean": round(
            float(np.mean(hist_matches)) if hist_matches else 0.0, 6
        ),
        "motion_support_mean": round(
            float(np.mean([item["motion_support"] for item in items])), 6
        ),
        "low_visibility_ratio": round(low_visibility_ratio, 6),
        "stability": round(stability, 6),
        "boundary_score": round(float(boundary_score), 6),
        "key_visual_state": {
            "tool_category": majority[0],
            "hand_present": bool(majority[1]),
            "contact_level": int(majority[2]),
        },
        "local_smoothed_key": [majority[0], bool(majority[1]), int(majority[2])],
    }
    return summary


def segment_stages(detection, config):
    segmentation_config = config.get("segmentation", {})
    confirm_frames = max(1, int(segmentation_config.get("state_confirm_frames", 2)))
    min_stage_frames = max(1, int(segmentation_config.get("min_stage_frames", 4)))
    smoothing_window = max(1, int(segmentation_config.get("smoothing_window", 3)))
    area_threshold = float(segmentation_config.get("area_change_threshold", 0.16))
    service_gap = max(1, int(segmentation_config.get("area_service_gap_frames", 3)))
    frames = detection["frames"]
    fps = float(detection["fps"])
    area_candidates = []
    if segmentation_config.get("enable_area_boundaries", True):
        area_candidates = _area_change_candidates(
            frames,
            smoothing_window,
            area_threshold,
            min_stage_frames,
            service_gap,
        )
    starts = _detect_start_indices(
        frames,
        confirm_frames,
        min_stage_frames,
        area_candidates=area_candidates,
        service_gap=service_gap,
    )
    if not starts:
        return {"boundaries": [], "stages": []}

    boundaries = []
    for start in starts:
        score, components = _boundary_score(frames, start, fps)
        boundaries.append(
            {
                "frame_index": int(start),
                "time_sec": round(start / fps, 6),
                "score": round(score, 6),
                "score_components": components,
            }
        )

    stages = []
    for stage_index, start in enumerate(starts):
        end = starts[stage_index + 1] - 1 if stage_index + 1 < len(starts) else len(frames) - 1
        if end < start:
            continue
        boundary_score = boundaries[stage_index]["score"] if stage_index < len(boundaries) else 0.0
        summary = _summarise_stage(frames, stage_index, start, end, boundary_score, fps)
        stage = {
            "stage_index": stage_index,
            "start_frame": int(start),
            "end_frame": int(end),
            "start_time_sec": round(start / fps, 6),
            "end_time_sec": round(end / fps, 6),
            "next_boundary_frame": (
                int(starts[stage_index + 1]) if stage_index + 1 < len(starts) else None
            ),
            "boundary_score": round(float(boundary_score), 6),
            "dominant_tool": summary["dominant_tool"],
            "tool_visible_ratio_mean": summary["tool_visible_ratio_mean"],
            "feature_summary": summary,
        }
        stages.append(stage)
    return {"boundaries": boundaries, "stages": stages}
