"""逐计量点滑动窗口统计与健康分级（业务要求 2）。"""
from __future__ import annotations

from typing import Any

from .common import (
    ABSENT,
    CHECKSUM,
    GRADE_DEGRADED,
    GRADE_INTERRUPTED,
    GRADE_NORMAL,
    NULL,
    SUCCESS,
    TIMEOUT,
    permille,
)
from .model import MeterPoint, NormalizedModel, Policy


def window_size_slots(meter: MeterPoint, policy: Policy) -> int:
    """窗口覆盖的周期数：允许缺口上限内能容纳的最大整周期数，至少 1。"""
    allowed = policy.allowed_gap_ticks[meter.service_level]
    return max(1, allowed // meter.period)


def _grade_for_ratio(ratio: int, policy: Policy) -> str:
    if ratio >= policy.grade_interrupt_permille:
        return GRADE_INTERRUPTED
    if ratio >= policy.grade_degrade_permille:
        return GRADE_DEGRADED
    return GRADE_NORMAL


def evaluate_windows(model: NormalizedModel, policy: Policy) -> dict[str, list[dict[str, Any]]]:
    """每个计量点按自身周期、步长 1 个周期滑动切窗并统计。

    窗口时长 = window_size_slots * period，不超过业务等级允许缺口时长上限。
    """
    result: dict[str, list[dict[str, Any]]] = {}
    for meter_id, meter in sorted(model.meters.items()):
        slots = model.series[meter_id]
        size = window_size_slots(meter, policy)
        windows: list[dict[str, Any]] = []
        if not slots:
            result[meter_id] = windows
            continue
        for start in range(0, len(slots)):
            end = min(start + size, len(slots))
            piece = slots[start:end]
            total = len(piece)
            success = sum(1 for item in piece if item["status"] == SUCCESS)
            timeout = sum(1 for item in piece if item["status"] == TIMEOUT)
            checksum = sum(1 for item in piece if item["status"] == CHECKSUM)
            null_count = sum(1 for item in piece if item["status"] == NULL)
            absent = sum(1 for item in piece if item["status"] == ABSENT)
            missing = total - success

            # 窗口内连续未成功的最长周期数
            longest = 0
            run = 0
            for item in piece:
                if item["status"] != SUCCESS:
                    run += 1
                    longest = max(longest, run)
                else:
                    run = 0

            latency_values = [
                item["latency_ms"] for item in piece if item["status"] == SUCCESS
            ]
            avg_latency = (
                sum(latency_values) // len(latency_values) if latency_values else 0
            )
            longest_ratio = permille(longest, total)
            tick_start = piece[0]["tick"]
            tick_end = piece[-1]["tick"] + meter.period
            windows.append(
                {
                    "window_id": f"{meter_id}#W{len(windows):04d}",
                    "meter_id": meter_id,
                    "window_index": len(windows),
                    "slot_start": start,
                    "slot_end": end,
                    "tick_start": tick_start,
                    "tick_end": tick_end,
                    "total_slots": total,
                    "success_points": success,
                    "missing_points": missing,
                    "absent_points": absent,
                    "timeout_points": timeout,
                    "checksum_points": checksum,
                    "null_points": null_count,
                    "max_consecutive_unsuccessful": longest,
                    "timeout_permille": permille(timeout, total),
                    "checksum_permille": permille(checksum, total),
                    "missing_permille": permille(missing, total),
                    "longest_run_permille": longest_ratio,
                    "avg_latency_ms": avg_latency,
                    "grade": _grade_for_ratio(longest_ratio, policy),
                }
            )
        result[meter_id] = windows
    return result
