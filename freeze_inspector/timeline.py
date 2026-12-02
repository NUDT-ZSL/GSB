"""按时间轴排列的冻结区间与成因标记文本视图。"""

from __future__ import annotations

CAUSE_MARKERS = {
    "transmission_freeze": "[冻结]",
    "true_static": "[静止]",
    "mixed_partial_freeze": "[混合]",
}


def format_timestamp(timestamp_ms: int) -> str:
    minutes, remainder = divmod(int(timestamp_ms), 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def render_timeline(
    intervals: list[dict],
    frame_records: list[dict],
    frame_interval_ms: int,
) -> str:
    """渲染按时间轴排序的纯文本视图，同时标注时间戳间断位置。"""
    lines = [
        "时间轴视图（按起始时间排序，F=帧号，T=解码时间戳）",
        "-" * 72,
    ]
    gap_frames = [
        record["frame_id"]
        for record in frame_records
        if not record["comparable"] and record["previous_frame_id"] is not None
    ]
    if gap_frames:
        lines.append(
            "时间戳间断位置（区间在此强制截断）: "
            + ", ".join(f"F{frame_id}" for frame_id in gap_frames)
        )
        lines.append("-" * 72)

    if not intervals:
        lines.append("未检测到冻结/静止区间。")
        return "\n".join(lines)

    for index, interval in enumerate(
        sorted(intervals, key=lambda item: item["start_timestamp_ms"]),
        start=1,
    ):
        marker = CAUSE_MARKERS.get(interval["cause"], "[未知]")
        start_ts = format_timestamp(interval["start_timestamp_ms"])
        end_ts = format_timestamp(interval["end_timestamp_ms"])
        lines.append(
            f"{index:02d} {marker} F{interval['start_frame']:>3}"
            f"..F{interval['end_frame']:<3} "
            f"持续{interval['duration_frames']:>2}帧 "
            f"T {start_ts} -> {end_ts}  {interval['cause_label']}"
        )
        evidence = interval.get("evidence", {})
        if evidence:
            lines.append(
                "     依据: 完全相等边 "
                f"{evidence['exact_equal_edges']}/{evidence['internal_edges']}，"
                f"能量 min/max/mean = "
                f"{evidence['energy_min']}/{evidence['energy_max']}/"
                f"{evidence['energy_mean']}"
            )
    lines.append("-" * 72)
    lines.append(
        f"标称帧间隔 {frame_interval_ms}ms；"
        "[冻结]=链路重复帧  [静止]=真实静止镜头  [混合]=交替段"
    )
    return "\n".join(lines)
