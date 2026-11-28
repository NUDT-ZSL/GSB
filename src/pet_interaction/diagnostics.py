from __future__ import annotations

from typing import Any


TREND_ZH = {
    "decreasing": "下降",
    "increasing": "上升",
    "flat": "平稳",
}


def _format_value(value: Any) -> str:
    return "null" if value is None else str(value)


def _format_vector(vector: list[float] | None) -> str:
    if vector is None:
        return "(null)"
    return "(" + ", ".join(f"{component:+.3f}" for component in vector) + ")"


def render_summary(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        "互动质量摘要",
        (
            f"  回合完整度 {summary['complete_turn_count']}/{summary['turn_count']}"
            f" ({summary['completeness_ratio'] * 100:.1f}%)"
        ),
        f"  平均注视保持 {summary['average_gaze_hold_ms']:.1f} ms",
        (
            "  平均回应延迟 "
            + (
                "无有效回应"
                if summary["average_response_delay_ms"] is None
                else f"{summary['average_response_delay_ms']:.1f} ms"
            )
        ),
    ]
    for item in summary["per_turn"]:
        phases = item["phases"]
        phase_text = "".join(
            marker
            for marker, present in (
                ("发", phases["initiation"]),
                ("应", phases["response"]),
                ("结", phases["end"]),
            )
            if present
        )
        lines.append(
            f"  {item['turn_id']} [{phase_text or '-'}] {item['quality']}"
            f" hold={item['gaze_hold_ms']}ms"
            + (
                ""
                if item["response_delay_ms"] is None
                else f" delay={item['response_delay_ms']}ms"
            )
        )
        for alert in item["alerts"]:
            lines.append(f"    ! {alert}")
    return "\n".join(lines)


def render_diagnostics(
    result: dict[str, Any],
    turn_id: str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> str:
    selected = [
        turn
        for turn in result["turns"]
        if turn_id is None or turn["turn_id"] == turn_id
    ]
    if turn_id is not None and not selected:
        raise KeyError(f"unknown turn id: {turn_id}")
    tracks = {track["frame"]: track for track in result["gaze_tracks"]}
    lines = [
        f"诊断视图 | project={result['project_id']} | fps={result['video']['fps']:g}",
        (
            "判定口径: 发起=手势与注视同道具且趋势下降；回应=注视确认且趋势不升；"
            "结束=注视离开且趋势回升；趋势=3帧位移多数票。"
        ),
    ]
    if not selected:
        lines.append("(没有可展示的回合)")
        return "\n".join(lines)

    for turn in selected:
        span = turn["frame_span"]
        lines.append("")
        lines.append(
            f"=== {turn['turn_id']} | {turn['prop_id']} | "
            f"{'完整' if turn['complete'] else '不完整'} ==="
        )
        lines.append(
            f"发起={turn['initiation_frame']} 回应={_format_value(turn['response_frame'])} "
            f"结束={_format_value(turn['end_frame'])} "
            f"评分={turn['initiation_score']:.6f} 注视帧数={turn['gaze_hold_frames']}"
        )
        source_ids = ", ".join(turn["merged_candidate_ids"])
        lines.append(f"候选来源: {source_ids}")
        lines.append("逐帧视线/手势轨迹:")
        for frame in range(int(span["start"]), int(span["end"]) + 1):
            if start_frame is not None and frame < start_frame:
                continue
            if end_frame is not None and frame > end_frame:
                continue
            track = tracks[frame]
            gesture = track["gesture"]
            gesture_text = "null"
            direction = "(null)"
            if gesture is not None:
                gesture_text = f"{gesture['prop_id']}({gesture['event_id']})"
                direction = _format_vector(gesture["direction"])
            state = next(
                item["state"]
                for item in turn["status_trajectory"]
                if item["frame"] == frame
            )
            lines.append(
                f"  F{frame:03d} {track['timecode_ms']:8.1f}ms state={state:<8} "
                f"gaze={_format_value(track['gaze_target'])} "
                f"angle={_format_value(track['angle_deg'])} "
                f"score={_format_value(track['score'])} "
                f"gesture={gesture_text} dir={direction} "
                f"trend={TREND_ZH[track['distance_trend']]} "
                f"distance={track['distance_to_owner_m']:.3f}m"
            )

        lines.append("判定依据关键帧:")
        for item in turn["key_frames"]["sequence"]:
            lines.append(f"  F{item['frame']:03d} {item['kind']}: {item['detail']}")
        lines.append(
            f"  注视切换: {turn['key_frames']['gaze_target_switches']}"
        )
        lines.append(
            f"  手势变化: {turn['key_frames']['gesture_target_changes']}"
        )
        lines.append(
            f"  趋势转折: {turn['key_frames']['trend_turns']}"
        )
        lines.append("证据摘要:")
        for evidence in turn["evidence"]:
            lines.append(f"  - {evidence}")

    lines.append("")
    lines.extend(render_summary(result).splitlines())
    return "\n".join(lines)

