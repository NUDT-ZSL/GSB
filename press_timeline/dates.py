"""Chinese numeral parsing and calendar interval conversion helpers."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional


CN_DIGITS = {
    "〇": 0,
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

MONTH_ALIASES = {
    "正": 1,
    "正月": 1,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
    "腊": 12,
    "腊月": 12,
}


def parse_cn_number(text: str) -> Optional[int]:
    """Parse Arabic or compact Chinese numerals used in newspaper dates.

    Supports ``3``, ``三``, ``十二``, ``二十``, ``二十一`` and the
    digit-by-digit year form ``一九三七``.
    """
    if text is None:
        return None
    value = text.strip().replace(" ", "")
    if not value:
        return None
    if value.isdigit():
        return int(value)

    if "十" in value:
        left, right = value.split("十", 1)
        tens = CN_DIGITS.get(left, 1) if left else 1
        ones = CN_DIGITS.get(right, 0) if right else 0
        if tens is None or ones is None:
            return None
        return tens * 10 + ones

    total = 0
    for char in value:
        if char not in CN_DIGITS:
            return None
        total = total * 10 + CN_DIGITS[char]
    return total


def parse_month(text: str) -> Optional[int]:
    if text in MONTH_ALIASES:
        return MONTH_ALIASES[text]
    return parse_cn_number(text)


def republic_year_to_gregorian(republic_year: int) -> int:
    """Convert a Republic-of-China year to a Gregorian year.

    民国元年 is 1912, so the offset is 1911.
    """
    return 1911 + republic_year


def month_bounds(year: int, month: int) -> tuple[date, date]:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def year_bounds(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def add_months(base: date, delta_months: int) -> date:
    """Add calendar months while clamping an invalid day to month end."""
    total_index = base.year * 12 + (base.month - 1) + delta_months
    year = total_index // 12
    month = total_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base.day, last_day))


def add_days(base: date, delta_days: int) -> date:
    return base + timedelta(days=delta_days)


def iso_day(value: date) -> str:
    return value.isoformat()


@dataclass(frozen=True)
class DateInterval:
    start: date
    end: date
    granularity: str
    rule: str

    def as_dict(self) -> dict[str, str]:
        return {
            "date_start": self.start.isoformat(),
            "date_end": self.end.isoformat(),
            "granularity": self.granularity,
            "interval_boundary_rule": self.rule,
        }


def closed_day_interval(value: date, rule: str) -> DateInterval:
    return DateInterval(value, value, "day", rule)


def interval_overlaps(left_start: str, left_end: str,
                      right_start: str, right_end: str) -> bool:
    left_s = date.fromisoformat(left_start)
    left_e = date.fromisoformat(left_end)
    right_s = date.fromisoformat(right_start)
    right_e = date.fromisoformat(right_end)
    return max(left_s, right_s) <= min(left_e, right_e)


def gap_days_earlier_end_to_later_start(earlier_end: str,
                                         later_start: str) -> int:
    return (date.fromisoformat(later_start) - date.fromisoformat(earlier_end)).days
