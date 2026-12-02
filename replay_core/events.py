"""玩家输入事件的时序排序与按逻辑帧分桶。"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from .model import BucketedEvent, InputEvent

ANOMALY_MISSING = "missing_timestamp"
ANOMALY_REGRESSION = "timestamp_regression"
ANOMALY_DUPLICATE = "timestamp_duplicate"


def bucket_events(
    events: Sequence[InputEvent], frame_ms: int
) -> Tuple[Dict[int, List[BucketedEvent]], List[BucketedEvent]]:
    """按事件序号升序处理，把每个事件恰好归入一个帧桶。

    时间戳缺失 / 回退 / 重复的事件：沿用前一有效时间戳推断归属帧，
    并打上异常标记。返回 (帧 -> 事件列表, 全部事件的扁平列表)。
    """
    if frame_ms <= 0:
        raise ValueError("frame_ms 必须为正整数")

    ordered = sorted(events, key=lambda e: e.seq)
    buckets: Dict[int, List[BucketedEvent]] = {}
    flat: List[BucketedEvent] = []
    last_valid_ts = None

    for ev in ordered:
        ts = ev.timestamp
        anomaly = None
        if ts is None:
            anomaly = ANOMALY_MISSING
            ts = last_valid_ts if last_valid_ts is not None else 0
        elif last_valid_ts is not None and ts < last_valid_ts:
            anomaly = ANOMALY_REGRESSION
            ts = last_valid_ts
        elif last_valid_ts is not None and ts == last_valid_ts:
            anomaly = ANOMALY_DUPLICATE
        if anomaly in (None, ANOMALY_DUPLICATE):
            last_valid_ts = ts

        frame = ts // frame_ms
        be = BucketedEvent(event=ev, frame=frame, anomaly=anomaly)
        buckets.setdefault(frame, []).append(be)
        flat.append(be)

    for frame_events in buckets.values():
        frame_events.sort(key=lambda be: be.event.seq)
    return buckets, flat
