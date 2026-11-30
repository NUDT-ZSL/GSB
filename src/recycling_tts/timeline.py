"""全局时间线构建。

韵律标记里音节与停顿是逻辑序列，音素调度里的 start_frame 仅在音素流内连续。
本模块把停顿帧插入到对应标点位置，生成全局帧时间线：
- 每个音素得到全局 start_frame/end_frame（供声码器与对齐使用）；
- 停顿得到全局帧区间（供声码器静音处理与对齐校验）。
"""

from __future__ import annotations

from typing import Any


def build_timeline(phoneme_schedule: list[dict[str, Any]],
                   prosody: dict[str, Any]) -> dict[str, Any]:
    marks = prosody["marks"]
    # 每个停顿标记只消费一次：用 (after_index, 序号) 区分同位置的多个标点
    pending: list[tuple[int, int]] = []
    for mark in marks:
        if mark["kind"] == "pause":
            pending.append((mark["after_index"], mark["frames"]))

    global_schedule = [dict(entry) for entry in phoneme_schedule]
    pause_ranges: list[dict[str, int]] = []
    cursor = 0
    current_syllable = -1

    def consume_pauses(syllable_index: int) -> None:
        nonlocal cursor
        remaining = []
        for after_index, length in pending:
            if after_index <= syllable_index:
                pause_ranges.append({
                    "after_syllable": after_index,
                    "start_frame": cursor,
                    "end_frame": cursor + length,
                    "frames": length,
                })
                cursor += length
            else:
                remaining.append((after_index, length))
        pending[:] = remaining

    for entry in global_schedule:
        if entry["syllable_index"] != current_syllable:
            if current_syllable >= 0:
                consume_pauses(current_syllable)
            current_syllable = entry["syllable_index"]
        entry["global_start_frame"] = cursor
        cursor += entry["frames"]
        entry["global_end_frame"] = cursor
    consume_pauses(current_syllable)

    total = cursor
    assert total == prosody["total_frames"], (total, prosody["total_frames"])
    pause_frames = {
        frame
        for item in pause_ranges
        for frame in range(item["start_frame"], item["end_frame"])
    }
    return {
        "global_schedule": global_schedule,
        "pause_ranges": pause_ranges,
        "pause_frames": pause_frames,
        "total_frames": total,
    }
