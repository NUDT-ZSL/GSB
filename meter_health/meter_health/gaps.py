"""连续数据缺口区间合并（业务要求 3）。

缺口直接在计量点的完整周期序列上做最大连续未成功游程合并，
天然跨越滑动窗口边界，不会因窗口切分产生重复或断开的区间；
同时回链缺口覆盖到的窗口，便于逐窗口核对。
"""
from __future__ import annotations

from typing import Any

from .common import SUCCESS
from .model import NormalizedModel, Policy


def build_gaps(
    model: NormalizedModel,
    policy: Policy,
    windows: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for meter_id, meter in sorted(model.meters.items()):
        slots = model.series[meter_id]
        allowed_ticks = policy.allowed_gap_ticks[meter.service_level]
        run_start: int | None = None
        gap_seq = 0

        def _flush(start_idx: int, end_idx_exclusive: int, seq: int) -> None:
            piece = slots[start_idx:end_idx_exclusive]
            tick_start = piece[0]["tick"]
            tick_end = piece[-1]["tick"] + meter.period
            duration = tick_end - tick_start
            touched = [
                window["window_id"]
                for window in windows.get(meter_id, [])
                if window["slot_start"] < end_idx_exclusive
                and window["slot_end"] > start_idx
            ]
            gaps.append(
                {
                    "gap_id": f"{meter_id}#G{seq:04d}",
                    "meter_id": meter_id,
                    "station": meter.station,
                    "service_level": meter.service_level,
                    "slot_start": start_idx,
                    "slot_end": end_idx_exclusive,
                    "tick_start": tick_start,
                    "tick_end": tick_end,
                    "duration_ticks": duration,
                    "missing_points": len(piece),
                    "statuses": [item["status"] for item in piece],
                    "allowed_gap_ticks": allowed_ticks,
                    "over_limit": duration > allowed_ticks,
                    "touched_windows": touched,
                }
            )

        for index, item in enumerate(slots):
            if item["status"] != SUCCESS:
                if run_start is None:
                    run_start = index
            elif run_start is not None:
                _flush(run_start, index, gap_seq)
                gap_seq += 1
                run_start = None
        if run_start is not None:
            _flush(run_start, len(slots), gap_seq)
    return gaps


def over_limit_gaps(gaps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """确定性顺序下的全部超限缺口。"""
    return [gap for gap in gaps if gap["over_limit"]]
