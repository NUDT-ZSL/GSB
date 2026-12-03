"""Missing-frame mask validation and run extraction."""

from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np

from .errors import (
    E_MASK_FORMAT,
    E_MASK_OUT_OF_RANGE,
    E_MASK_OVERLAP,
    E_MASK_REVERSED,
    BusinessError,
)

Interval = tuple[int, int]


def _as_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise BusinessError(
            E_MASK_FORMAT,
            f"掩码区间 {field} 必须是整数帧号",
            details={"value": repr(value), "field": field},
        )
    return int(value)


def validate_intervals(
    n_frames: int, intervals: Iterable[Sequence[object]]
) -> list[Interval]:
    """Validate inclusive ``[start, end]`` intervals.

    Rules: integer endpoints, ``0 <= start <= end < n_frames``, no overlap.
    Adjacent intervals (end + 1 == next start) are allowed and later merge into
    one detected segment.
    """
    if not isinstance(n_frames, (int, np.integer)) or isinstance(n_frames, bool):
        raise BusinessError(E_MASK_FORMAT, "n_frames 必须是整数", details={"n_frames": n_frames})
    n_frames = int(n_frames)
    if n_frames <= 0:
        raise BusinessError(E_MASK_FORMAT, "n_frames 必须为正整数", details={"n_frames": n_frames})

    normalized: list[Interval] = []
    for raw in intervals:
        if not isinstance(raw, (list, tuple, np.ndarray)) or len(raw) != 2:
            raise BusinessError(
                E_MASK_FORMAT,
                "每个缺帧区间必须是 [start, end] 两元素数组",
                details={"interval": repr(raw)},
            )
        start = _as_int(raw[0], "start")
        end = _as_int(raw[1], "end")
        if start > end:
            raise BusinessError(
                E_MASK_REVERSED,
                f"缺帧区间起止颠倒: start={start} > end={end}",
                details={"start": start, "end": end},
            )
        if start < 0 or end >= n_frames:
            raise BusinessError(
                E_MASK_OUT_OF_RANGE,
                f"缺帧区间 [{start}, {end}] 越界（视频共 {n_frames} 帧，合法帧号 0..{n_frames - 1}）",
                details={"start": start, "end": end, "n_frames": n_frames},
            )
        normalized.append((start, end))

    normalized.sort()
    for idx in range(1, len(normalized)):
        prev_start, prev_end = normalized[idx - 1]
        cur_start, cur_end = normalized[idx]
        if cur_start <= prev_end:
            raise BusinessError(
                E_MASK_OVERLAP,
                f"缺帧区间重叠: [{prev_start}, {prev_end}] 与 [{cur_start}, {cur_end}]",
                details={
                    "previous": [prev_start, prev_end],
                    "current": [cur_start, cur_end],
                },
            )
    return normalized


def intervals_from_mask(mask: np.ndarray) -> list[Interval]:
    """Extract inclusive runs of 1-valued frames from a per-frame mask."""
    values = np.asarray(mask).reshape(-1)
    runs: list[Interval] = []
    start: int | None = None
    for index, value in enumerate(values):
        flag = bool(int(value) != 0)
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, len(values) - 1))
    return runs


def mask_from_intervals(n_frames: int, intervals: Sequence[Interval]) -> np.ndarray:
    mask = np.zeros(n_frames, dtype=np.uint8)
    for start, end in intervals:
        mask[int(start): int(end) + 1] = 1
    return mask


def validate_mask_array(mask: np.ndarray, n_frames: int) -> None:
    """Validate a persisted/input per-frame mask array shape and values."""
    arr = np.asarray(mask)
    if arr.ndim != 1 or arr.shape[0] != n_frames:
        raise BusinessError(
            E_MASK_FORMAT,
            f"掩码形状非法: 期望 ({n_frames},)，实际 {arr.shape}",
            details={"expected_shape": [n_frames], "actual_shape": list(arr.shape)},
        )
    unique = np.unique(arr)
    if any(int(v) not in (0, 1) for v in unique):
        raise BusinessError(
            E_MASK_FORMAT,
            "掩码只允许 0/1 值",
            details={"unique_values": [int(v) for v in unique]},
        )
