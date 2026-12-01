"""时间解析与分钟偏移工具。

所有调度时间统一换算为相对检修窗口起点的整数分钟偏移，
输出时再还原为带时区的 ISO 字符串，避免浮点时间误差。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Union

ISO_FMT = "%Y-%m-%dT%H:%M:%S%z"


def parse_dt(value: str) -> datetime:
    """解析 ISO 8601 时间字符串（数据中统一使用 +08:00 偏移）。"""
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
    return dt


def to_offset(dt: datetime, base: datetime) -> int:
    """把绝对时刻换算为相对窗口起点的整数分钟偏移（四舍五入）。"""
    delta = dt - base
    return int(round(delta.total_seconds() / 60.0))


def from_offset(base: datetime, offset_min: int) -> datetime:
    return base + timedelta(minutes=int(offset_min))


def iso_at(base: datetime, offset_min: int) -> str:
    """窗口起点 + 偏移分钟 -> ISO 字符串。"""
    return from_offset(base, offset_min).strftime(ISO_FMT)


def hm(offset_min: Union[int, float]) -> str:
    """分钟偏移 -> HH:MM（报告中相对窗口起点的钟点）。"""
    total = int(round(offset_min))
    sign = "-" if total < 0 else ""
    total = abs(total)
    return f"{sign}{total // 60:02d}:{total % 60:02d}"
