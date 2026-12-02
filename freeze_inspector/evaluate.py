"""检测区间与注入真值逐区间对照评估。"""

from __future__ import annotations


def _overlap(left: dict, right: dict) -> bool:
    return not (
        left["end_frame"] < right["start_frame"]
        or right["end_frame"] < left["start_frame"]
    )


def evaluate_intervals(
    detected: list[dict], truth: list[dict]
) -> dict:
    """按起始帧对齐真值与检测结果，输出漏检、误报与帧级持续偏差。

    匹配规则：先按起始帧一一对应；起始帧不同但区间有重叠时仍视为匹配，
    并单独报告 start_frame_delta；完全无重叠的真值记漏检、检测记误报。
    """
    truth_remaining = list(range(len(truth)))
    detected_remaining = list(range(len(detected)))
    matched: list[dict] = []

    # 第一轮：严格按起始帧对齐。
    truth_by_start = {item["start_frame"]: idx for idx, item in enumerate(truth)}
    for det_idx, item in enumerate(detected):
        truth_idx = truth_by_start.get(item["start_frame"])
        if truth_idx is not None and truth_idx in truth_remaining:
            truth_remaining.remove(truth_idx)
            detected_remaining.remove(det_idx)
            matched.append((det_idx, truth_idx))

    # 第二轮：起始帧未对齐但存在帧重叠的区间配对。
    for det_idx in list(detected_remaining):
        for truth_idx in list(truth_remaining):
            if _overlap(detected[det_idx], truth[truth_idx]):
                truth_remaining.remove(truth_idx)
                detected_remaining.remove(det_idx)
                matched.append((det_idx, truth_idx))
                break

    match_details: list[dict] = []
    for det_idx, truth_idx in matched:
        det_item = detected[det_idx]
        truth_item = truth[truth_idx]
        match_details.append(
            {
                "start_frame": det_item["start_frame"],
                "detected_end_frame": det_item["end_frame"],
                "truth_end_frame": truth_item["end_frame"],
                "detected_duration": det_item["duration_frames"],
                "truth_duration": truth_item["duration_frames"],
                "duration_delta_frames": det_item["duration_frames"]
                - truth_item["duration_frames"],
                "start_frame_delta": det_item["start_frame"]
                - truth_item["start_frame"],
                "detected_cause": det_item["cause"],
                "truth_cause": truth_item["cause"],
                "cause_match": det_item["cause"] == truth_item["cause"],
            }
        )

    missed = [
        {
            "start_frame": truth[idx]["start_frame"],
            "end_frame": truth[idx]["end_frame"],
            "duration_frames": truth[idx]["duration_frames"],
            "truth_cause": truth[idx]["cause"],
            "owned_frames": list(
                range(truth[idx]["start_frame"], truth[idx]["end_frame"] + 1)
            ),
        }
        for idx in truth_remaining
    ]
    false_alarms = [
        {
            "start_frame": detected[idx]["start_frame"],
            "end_frame": detected[idx]["end_frame"],
            "duration_frames": detected[idx]["duration_frames"],
            "detected_cause": detected[idx]["cause"],
            "owned_frames": list(
                range(
                    detected[idx]["start_frame"],
                    detected[idx]["end_frame"] + 1,
                )
            ),
        }
        for idx in detected_remaining
    ]

    cause_correct = sum(1 for item in match_details if item["cause_match"])
    return {
        "truth_count": len(truth),
        "detected_count": len(detected),
        "matched_count": len(match_details),
        "missed_count": len(missed),
        "false_alarm_count": len(false_alarms),
        "cause_correct_count": cause_correct,
        "matches": sorted(match_details, key=lambda item: item["start_frame"]),
        "missed_intervals": missed,
        "false_alarm_intervals": false_alarms,
    }
