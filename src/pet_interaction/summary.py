from __future__ import annotations

from typing import Any


def _round(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(float(value), digits)


def build_summary(turns: list[dict[str, Any]], fps: float, config: dict[str, Any]) -> dict[str, Any]:
    threshold_config = config["summary"]
    min_hold_ms = float(threshold_config["min_gaze_hold_ms"])
    max_delay_ms = float(threshold_config["max_response_delay_ms"])
    frame_ms = 1000.0 / fps

    per_turn: list[dict[str, Any]] = []
    complete_turn_ids: list[str] = []
    incomplete_turn_ids: list[str] = []
    low_hold_turn_ids: list[str] = []
    slow_response_turn_ids: list[str] = []
    holds: list[float] = []
    delays: list[float] = []

    for turn in turns:
        turn_id = turn["turn_id"]
        response_frame = turn["response_frame"]
        end_detected = bool(turn["end_detected"])
        response_delay_ms = (
            None if response_frame is None else (int(response_frame) - int(turn["initiation_frame"])) * frame_ms
        )
        gaze_hold_ms = int(turn["gaze_hold_frames"]) * frame_ms
        holds.append(gaze_hold_ms)
        if response_delay_ms is not None:
            delays.append(response_delay_ms)

        missing_stages: list[str] = []
        if response_frame is None:
            missing_stages.append("response")
        if not end_detected:
            missing_stages.append("end")
        complete = not missing_stages
        if complete:
            complete_turn_ids.append(turn_id)
        else:
            incomplete_turn_ids.append(turn_id)

        alerts: list[str] = []
        if response_frame is None:
            alerts.append("缺少回应阶段")
        if not end_detected:
            alerts.append("缺少结束阶段")
        if gaze_hold_ms < min_hold_ms:
            low_hold_turn_ids.append(turn_id)
            alerts.append(f"注视保持 {gaze_hold_ms:.1f} ms 低于阈值 {min_hold_ms:.1f} ms")
        if response_delay_ms is not None and response_delay_ms > max_delay_ms:
            slow_response_turn_ids.append(turn_id)
            alerts.append(f"回应延迟 {response_delay_ms:.1f} ms 高于阈值 {max_delay_ms:.1f} ms")

        if not complete:
            quality = "incomplete"
        elif alerts:
            quality = "needs_attention"
        else:
            quality = "good"
        per_turn.append(
            {
                "turn_id": turn_id,
                "prop_id": turn["prop_id"],
                "complete": complete,
                "phases": {
                    "initiation": True,
                    "response": response_frame is not None,
                    "end": end_detected,
                },
                "missing_stages": missing_stages,
                "gaze_hold_frames": turn["gaze_hold_frames"],
                "gaze_hold_ms": _round(gaze_hold_ms),
                "response_delay_frames": (
                    None if response_frame is None else int(response_frame) - int(turn["initiation_frame"])
                ),
                "response_delay_ms": _round(response_delay_ms),
                "alerts": alerts,
                "quality": quality,
            }
        )

    turn_count = len(turns)
    complete_ratio = (len(complete_turn_ids) / turn_count) if turn_count else 0.0
    average_hold_ms = (sum(holds) / len(holds)) if holds else 0.0
    average_delay_ms = (sum(delays) / len(delays)) if delays else None
    return {
        "turn_count": turn_count,
        "complete_turn_count": len(complete_turn_ids),
        "completeness_ratio": _round(complete_ratio, 6),
        "average_gaze_hold_ms": _round(average_hold_ms),
        "average_response_delay_ms": _round(average_delay_ms),
        "thresholds": {
            "min_gaze_hold_ms": min_hold_ms,
            "max_response_delay_ms": max_delay_ms,
        },
        "complete_turn_ids": complete_turn_ids,
        "incomplete_turn_ids": incomplete_turn_ids,
        "low_gaze_hold_turn_ids": low_hold_turn_ids,
        "slow_response_turn_ids": slow_response_turn_ids,
        "per_turn": per_turn,
    }

