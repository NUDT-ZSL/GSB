"""逻辑时刻解析与格式化。

题目中的“逻辑时刻”统一以 UTC ISO-8601 字符串落盘（例如
``2026-12-08T00:00:00Z``），也接受不带时区的本地无时区时间（按 UTC 处理）
以及 Unix 秒整数/浮点。所有比较都在 aware datetime 上进行，保证跨文件、
跨运行的确定性。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Union

LogicalTime = Union[str, int, float, datetime]

UTC = timezone.utc


def parse_time(value: LogicalTime | None) -> datetime:
    """把多种逻辑时刻表达解析为 aware UTC datetime。"""
    if value is None:
        raise ValueError("逻辑时刻不能为空")
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=UTC)
    text = str(value).strip()
    if text == "":
        raise ValueError("逻辑时刻不能为空字符串")
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"无法解析逻辑时刻: {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_time(dt: datetime) -> str:
    """格式化为秒精度 UTC ``...Z`` 字符串。"""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def add_hours(dt: datetime, hours: int | float) -> datetime:
    return dt + timedelta(hours=float(hours))


def hours_between(later: datetime, earlier: datetime) -> float:
    return (later - earlier).total_seconds() / 3600.0


def canonical_shard_id(session_id: str, shard_index: int) -> str:
    """会话标识 + 分片编号的全局分片键默认表达。"""
    return f"{session_id}#p{int(shard_index):03d}"
