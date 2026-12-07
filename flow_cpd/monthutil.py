"""Helpers for representing calendar months as ``YYYYMM`` integers."""

from __future__ import annotations


def shift_month(month: int, delta: int) -> int:
    """Return the month ``delta`` months away from ``month`` (YYYYMM)."""
    year = month // 100
    mon = month % 100
    total = year * 12 + (mon - 1) + delta
    return (total // 12) * 100 + (total % 12) + 1


def month_range(start: int, end: int) -> list[int]:
    """Inclusive list of consecutive months from ``start`` to ``end``."""
    if end < start:
        return []
    count = (end // 100 - start // 100) * 12 + (end % 100 - start % 100) + 1
    return [shift_month(start, i) for i in range(count)]


def month_diff(start: int, end: int) -> int:
    """Number of month steps from ``start`` to ``end`` (end minus start)."""
    return (end // 100 - start // 100) * 12 + (end % 100 - start % 100)


def parse_month(value) -> int:
    """Parse strings such as ``2021-03`` or ints such as ``202103``."""
    if isinstance(value, int):
        return value
    text = str(value).strip().replace("/", "-")
    if "-" in text:
        year, mon = text.split("-")[:2]
        return int(year) * 100 + int(mon)
    return int(text)
