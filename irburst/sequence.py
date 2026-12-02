"""依据相机位置编号与触发时刻把帧归并为连续片段。

检测三类问题并修复：

* ``duplicate``：同一相机出现相同 tick，若帧内容不同则无法归并 -> E_SEQ；
  内容相同（重放/重复登记）则去重保留首次出现的帧。
* ``regression``：tick 相对前一帧回退，按片段内单调递增规则重排。
* ``jump``：相邻 tick 差值超过 ``max_gap_ticks``，切分为新片段。

每个片段输出带逐帧清晰度与信噪比的索引。
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import SequenceConfig
from .errors import SequenceError


@dataclass(frozen=True)
class SequenceFrame:
    frame_id: str
    event_id: str
    camera_id: str
    tick: int
    content_hash: str
    sharpness: float
    snr: float


def build_segments(frames: list, cfg: SequenceConfig,
                   strict: bool = False):
    """返回（片段列表、修复动作列表、E_SEQ 错误列表）。"""
    errors: list[SequenceError] = []
    repairs: list[dict] = []
    segments: list[dict] = []

    for camera_id in sorted({f.camera_id for f in frames}):
        camera_frames = [f for f in frames if f.camera_id == camera_id]
        seen_ticks: dict[int, SequenceFrame] = {}
        accepted: list[SequenceFrame] = []
        for frame in camera_frames:
            if frame.tick in seen_ticks:
                earlier = seen_ticks[frame.tick]
                if earlier.content_hash == frame.content_hash:
                    repairs.append({
                        "type": "duplicate_dedup",
                        "frame_id": frame.frame_id,
                        "tick": frame.tick,
                        "kept": earlier.frame_id,
                    })
                    continue
                reason = (f"tick {frame.tick} 与 {earlier.frame_id} 重复"
                          "但帧内容不一致，无法归并")
                error = SequenceError(frame.frame_id, reason)
                errors.append(error)
                if strict:
                    raise error
                continue
            seen_ticks[frame.tick] = frame
            accepted.append(frame)

        ordered = sorted(accepted, key=lambda f: (f.tick, f.frame_id))
        original_order = [f.frame_id for f in camera_frames]
        ordered_ids = [f.frame_id for f in ordered]
        if original_order != ordered_ids and [
            f.frame_id for f in accepted
        ] != ordered_ids:
            repairs.append({
                "type": "regression_reorder",
                "camera_id": camera_id,
                "from_order": [f.frame_id for f in accepted],
                "to_order": ordered_ids,
            })

        current: list[SequenceFrame] = []
        segment_index = 0

        def flush() -> None:
            nonlocal current, segment_index
            if not current:
                return
            segment_index += 1
            segments.append({
                "segment_id": f"{camera_id}_S{segment_index:02d}",
                "camera_id": camera_id,
                "start_tick": current[0].tick,
                "end_tick": current[-1].tick,
                "frame_count": len(current),
                "frames": [
                    {
                        "frame_id": f.frame_id,
                        "event_id": f.event_id,
                        "tick": f.tick,
                        "sharpness": round(f.sharpness, 6),
                        "snr": round(f.snr, 6),
                    }
                    for f in current
                ],
            })
            current = []

        previous_tick = None
        for frame in ordered:
            if previous_tick is not None:
                gap = frame.tick - previous_tick
                if gap > cfg.max_gap_ticks:
                    flush()
                    repairs.append({
                        "type": "jump_split",
                        "camera_id": camera_id,
                        "tick": frame.tick,
                        "gap": gap,
                    })
                elif gap < 0:  # 理论上已被排序消除，保留防御性分支
                    reason = f"tick {frame.tick} 相对 {previous_tick} 回退"
                    error = SequenceError(frame.frame_id, reason)
                    errors.append(error)
                    if strict:
                        raise error
            current.append(frame)
            previous_tick = frame.tick
        flush()
    return segments, repairs, errors
