"""统一整数时间基换算（解析侧实现）。

统一时间基：centisecond（cs，1/100 秒），所有 cue 时刻最终为非负整数 tick。

约定（与 ``truthmath.py`` 的独立手算 oracle 完全一致）：
* 拍号来源：``time_ms = beat * (60000 / bpm) + beat_offset_ms``，
  再按 ``t_cs = round_half_up(time_ms / 10)`` 取整到 1/100 秒。
* 绝对时刻来源：秒数（数值或 ``HH:MM:SS[.fff]`` 时码）直接换算到 cs，
  采用四舍五入（ROUND_HALF_UP）取整；输入本身只有两位小数时即为精确值。

使用 Decimal 进行有理运算，避免二进制浮点在 .5 边界上的误差。
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, getcontext
from typing import Any, Dict, Optional

getcontext().prec = 50


def _half_up_to_int(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_timecode_to_seconds(value: str) -> Decimal:
    """解析 ``HH:MM:SS`` / ``MM:SS`` / 带小数秒的时码为 Decimal 秒。"""
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"无法解析时码: {value!r}")
    numbers = [Decimal(part) for part in parts]
    if len(numbers) == 2:
        minutes, seconds = numbers
        hours = Decimal(0)
    else:
        hours, minutes, seconds = numbers
    return hours * Decimal(3600) + minutes * Decimal(60) + seconds


def absolute_to_cs(value: Any) -> int:
    """绝对时刻 -> 整数 cs。数值按秒解释，字符串含 ``:`` 按时码解释。"""
    if isinstance(value, str) and ":" in value:
        seconds = parse_timecode_to_seconds(value)
        return _half_up_to_int(seconds * Decimal(100))
    seconds = Decimal(str(value))
    return _half_up_to_int(seconds * Decimal(100))


def beat_to_cs(beat: Any, bpm: Any, beat_offset_ms: Any = 0) -> int:
    """拍号时刻 -> 整数 cs。"""
    beat_ms = Decimal(60000) / Decimal(str(bpm))
    total_ms = Decimal(str(beat)) * beat_ms + Decimal(str(beat_offset_ms))
    return _half_up_to_int(total_ms / Decimal(10))


def cue_time_detail(cue: Dict[str, Any], default_bpm: float) -> Dict[str, Any]:
    """返回 cue 的换算结果与可手算复核的中间量。"""
    source = cue.get("time_source", "absolute")
    detail: Dict[str, Any] = {"time_source": source}
    if source == "beat":
        bpm = cue.get("bpm", default_bpm)
        beat = cue.get("beat", 0)
        offset_ms = cue.get("beat_offset_ms", 0) or 0
        beat_ms = Decimal(60000) / Decimal(str(bpm))
        total_ms = Decimal(str(beat)) * beat_ms + Decimal(str(offset_ms))
        t_cs = _half_up_to_int(total_ms / Decimal(10))
        detail.update(
            {
                "bpm": bpm,
                "beat": beat,
                "beat_offset_ms": offset_ms,
                "beat_duration_ms": str(beat_ms),
                "raw_time_ms": str(total_ms),
                "raw_time_cs": str(total_ms / Decimal(10)),
                "rounding": "ROUND_HALF_UP",
                "t_cs": t_cs,
            }
        )
        return detail
    if source == "absolute":
        if cue.get("absolute_timecode") is not None:
            raw_seconds = parse_timecode_to_seconds(cue["absolute_timecode"])
            origin = f"timecode:{cue['absolute_timecode']}"
        else:
            raw_seconds = Decimal(str(cue.get("absolute_time_s", 0)))
            origin = f"seconds:{cue.get('absolute_time_s', 0)}"
        raw_cs = raw_seconds * Decimal(100)
        t_cs = _half_up_to_int(raw_cs)
        detail.update(
            {
                "origin": origin,
                "raw_time_s": str(raw_seconds),
                "raw_time_cs": str(raw_cs),
                "rounding": "ROUND_HALF_UP",
                "t_cs": t_cs,
            }
        )
        return detail
    raise ValueError(f"未知 time_source: {source!r}（cue={cue.get('cue_id')}）")


def cue_time_cs(cue: Dict[str, Any], default_bpm: float) -> int:
    return int(cue_time_detail(cue, default_bpm)["t_cs"])


def seconds_to_cs(value: Any) -> int:
    """把时长秒数（fade/duration）换算为 cs，同样半入取整。"""
    if value is None:
        return 0
    return _half_up_to_int(Decimal(str(value)) * Decimal(100))
