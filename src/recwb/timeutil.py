"""时间戳解析与格式化工具。"""

from __future__ import annotations

from datetime import datetime


def parse_ts(value: str) -> datetime:
    """解析 ISO-8601 时间戳，兼容结尾 Z；失败抛出 ValueError。"""
    if value is None:
        raise ValueError("空时间戳")
    text = str(value).strip()
    if not text:
        raise ValueError("空时间戳")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    return dt


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")
