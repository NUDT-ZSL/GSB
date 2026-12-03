"""逻辑时刻解析与格式化。

内部统一使用“整数秒级 Unix 时间戳”表示探测逻辑时刻；原始记录可能是
秒级 epoch、毫秒级 epoch 或 ISO-8601 字符串，由归一化层按固件方言指定
单位后调用这里的函数。
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any, Optional

CST = timezone(timedelta(hours=8), name="Asia/Shanghai")


class TimeParseError(ValueError):
    """无法把原始时刻解析为逻辑秒。"""


def to_epoch_seconds(value: Any, unit: Optional[str] = None) -> int:
    """把多种时刻表示归一为整数秒。

    unit: ``"s"`` / ``"ms"`` 可显式指定数值单位；为 None 时按数量级猜测。
    ISO 字符串不受 unit 影响。
    """
    if value is None or value == "":
        raise TimeParseError("时刻为空")

    if isinstance(value, bool):
        raise TimeParseError(f"非法时刻: {value!r}")

    if isinstance(value, (int, float)):
        return _numeric_to_seconds(float(value), unit)

    if isinstance(value, str):
        text = value.strip()
        if text == "":
            raise TimeParseError("时刻为空字符串")
        # 纯数字字符串按 epoch 处理
        try:
            number = float(text)
            if text.replace(".", "", 1).replace("-", "", 1).isdigit() or _looks_numeric(text):
                return _numeric_to_seconds(number, unit)
        except ValueError:
            pass
        iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(iso_text)
        except ValueError as exc:
            raise TimeParseError(f"无法解析时刻字符串: {value!r}") from exc
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=CST)
        return int(dt.timestamp())

    raise TimeParseError(f"不支持的时刻类型: {type(value).__name__}")


def _looks_numeric(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def _numeric_to_seconds(number: float, unit: Optional[str]) -> int:
    if number < 0:
        raise TimeParseError(f"时刻为负: {number}")
    if unit == "ms":
        return int(number // 1000)
    if unit == "s":
        return int(number)
    # 数量级启发：2001-09 之后的秒级时间戳约为 1e9；毫秒约为 1e12。
    if number >= 1_000_000_000_000:
        return int(number // 1000)
    if number >= 1_000_000_000:
        return int(number)
    raise TimeParseError(f"数值时刻超出合理范围: {number}")


def to_iso_cst(epoch_seconds: int) -> str:
    """把秒级 epoch 格式化为 +08:00 的 ISO-8601 字符串。"""
    return datetime.fromtimestamp(int(epoch_seconds), tz=CST).isoformat(timespec="seconds")


def base_clock(year: int = 2026, month: int = 12, day: int = 3,
               hour: int = 8, minute: int = 0, second: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, second, tzinfo=CST).timestamp())
