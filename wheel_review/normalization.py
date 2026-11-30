from __future__ import annotations

import re
from datetime import date, timedelta

from .models import AxleMention


CHINESE_DIGITS = {
    "零": 0,
    "〇": 0,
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

DEFECT_ALIASES = {
    "擦伤": "擦伤",
    "擦痕": "擦伤",
    "擦划伤": "擦伤",
    "剥离": "剥离",
    "剥落": "剥离",
    "裂纹": "裂纹",
    "裂缝": "裂纹",
    "裂损": "裂纹",
}

DEFECT_PATTERN = "|".join(
    sorted((re.escape(alias) for alias in DEFECT_ALIASES), key=len, reverse=True)
)

_WHEEL_PATTERNS = (
    re.compile(r"(?<![A-Za-z])LW\s*[-－—]?\s*(\d{1,5})(?!\d)", re.IGNORECASE),
    re.compile(r"轮对\s*(?:编号\s*)?[-－—:：]?\s*(\d{1,5})"),
)


def _parse_chinese_number(value: str) -> int | None:
    value = value.strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if value in CHINESE_DIGITS:
        return CHINESE_DIGITS[value]
    if "十" in value:
        left, right = value.split("十", 1)
        tens = CHINESE_DIGITS.get(left, 1) if left else 1
        ones = CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if "百" in value:
        left, right = value.split("百", 1)
        hundreds = CHINESE_DIGITS.get(left, 1) if left else 1
        return hundreds * 100 + (_parse_chinese_number(right) or 0)
    return None


def normalize_wheel_id(raw: str | None) -> str | None:
    """把 LW-023、LW023、轮对023 等写法统一为 LW-023。"""
    if raw is None:
        return None
    text = raw.strip().replace("（", "(").replace("）", ")")
    if not text:
        return None
    for pattern in _WHEEL_PATTERNS:
        match = pattern.search(text)
        if match:
            number = int(match.group(1))
            return f"LW-{number:03d}"
    if re.fullmatch(r"\d{1,5}", text):
        return f"LW-{int(text):03d}"
    return None


def find_wheel_mentions(text: str) -> list[tuple[str, int, int]]:
    matches: list[tuple[str, int, int]] = []
    for pattern in _WHEEL_PATTERNS:
        for match in pattern.finditer(text):
            normalized = normalize_wheel_id(match.group(0))
            if normalized:
                matches.append((normalized, match.start(), match.end()))
    matches.sort(key=lambda item: (item[1], -(item[2] - item[1])))
    result: list[tuple[str, int, int]] = []
    for mention in matches:
        if result and mention[1] < result[-1][2]:
            continue
        result.append(mention)
    return result


def parse_wheel_ids(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    result: list[str] = []
    for normalized, _, _ in find_wheel_mentions(raw):
        if normalized not in result:
            result.append(normalized)
    if not result:
        normalized = normalize_wheel_id(raw)
        if normalized:
            result.append(normalized)
    return tuple(result)


_AXLE_AFTER = re.compile(
    r"(?:第\s*)?([零〇一二两三四五六七八九十百\d]{1,3})\s*(?:位)?轴"
    r"\s*(?:的)?\s*(左侧|右侧|左边|右边|左轮|右轮|左|右)?"
)
_AXLE_SIDE_FIRST = re.compile(
    r"(左侧|右侧|左边|右边|左轮|右轮|左|右)\s*(?:第\s*)?"
    r"([零〇一二两三四五六七八九十百\d]{1,3})\s*(?:位)?轴"
)


def _normalize_side(raw: str | None) -> str | None:
    if not raw:
        return None
    if raw.startswith("左"):
        return "左"
    if raw.startswith("右"):
        return "右"
    return None


def find_axle_mentions(text: str) -> list[AxleMention]:
    candidates: list[AxleMention] = []
    for match in _AXLE_AFTER.finditer(text):
        number = _parse_chinese_number(match.group(1))
        if number is None:
            continue
        side = _normalize_side(match.group(2))
        canonical = f"{number}轴" + (f"-{side}" if side else "")
        candidates.append(
            AxleMention(
                raw=match.group(0).strip(),
                canonical=canonical,
                start=match.start(),
                end=match.end(),
            )
        )
    for match in _AXLE_SIDE_FIRST.finditer(text):
        number = _parse_chinese_number(match.group(2))
        if number is None:
            continue
        side = _normalize_side(match.group(1))
        canonical = f"{number}轴" + (f"-{side}" if side else "")
        candidates.append(
            AxleMention(
                raw=match.group(0).strip(),
                canonical=canonical,
                start=match.start(),
                end=match.end(),
            )
        )
    candidates.sort(key=lambda item: (item.start, -(item.end - item.start)))
    result: list[AxleMention] = []
    for candidate in candidates:
        if result and candidate.start < result[-1].end:
            continue
        result.append(candidate)
    return result


def canonicalize_axle(raw: str | None) -> str | None:
    if not raw:
        return None
    mentions = find_axle_mentions(raw)
    if mentions:
        return mentions[0].canonical
    return None


def canonicalize_defect_type(raw: str | None) -> str | None:
    if not raw:
        return None
    return DEFECT_ALIASES.get(raw.strip(), raw.strip())


def parse_iso_or_chinese_date(raw: str | None) -> date | None:
    if not raw:
        return None
    text = raw.strip()
    match = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", text)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def add_days(base: date, days: int) -> date:
    return base + timedelta(days=days)
