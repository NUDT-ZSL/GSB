"""Schedule parsing and overlap helpers used by indexing and scoring."""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence


DAY_ORDER = {
    "周一": 1, "星期一": 1, "周1": 1,
    "周二": 2, "星期二": 2, "周2": 2,
    "周三": 3, "星期三": 3, "周3": 3,
    "周四": 4, "星期四": 4, "周4": 4,
    "周五": 5, "星期五": 5, "周5": 5,
    "周六": 6, "星期六": 6, "周6": 6,
    "周日": 7, "周天": 7, "星期日": 7, "星期天": 7, "周7": 7,
}

DAY_CANONICAL = {
    1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日",
}

WEEKDAYS = {"周一", "周二", "周三", "周四", "周五"}
WEEKEND = {"周六", "周日"}


def normalize_day(value: object) -> Optional[str]:
    text = str(value or "").strip()
    return DAY_ORDER.get(text)


def canonical_day(value: object) -> Optional[str]:
    number = normalize_day(value)
    return DAY_CANONICAL.get(number) if number else None


def period_for_time(start: str, end: str = "") -> str:
    hour = _hour(start)
    if hour < 12:
        return "上午"
    if hour < 18:
        return "下午"
    return "晚上"


def _hour(value: str) -> int:
    match = re.search(r"(\d{1,2})", str(value))
    if not match:
        return 8
    return int(match.group(1))


def normalize_schedule(value: object) -> Optional[List[dict]]:
    """Normalise common schedule representations."""

    if value is None:
        return None
    records: List[object]
    if isinstance(value, list):
        records = value
    elif isinstance(value, dict):
        records = [value]
    elif isinstance(value, str):
        parsed = parse_schedule_text(value)
        return [parsed] if parsed else None
    else:
        return None

    normalised: List[dict] = []
    for record in records:
        parsed = _normalize_one_schedule(record)
        if parsed:
            normalised.append(parsed)
    return normalised or None


def parse_schedule_text(text: str) -> Optional[dict]:
    day_match = re.search(r"(周[一二三四五六日天1-7]|星期[一二三四五六日天1-7])", text)
    time_match = re.search(r"(\d{1,2}[:：]\d{2})\s*[-~至到]\s*(\d{1,2}[:：]\d{2})", text)
    if not day_match or not time_match:
        return None
    day = canonical_day(day_match.group(1))
    start = time_match.group(1).replace("：", ":")
    end = time_match.group(2).replace("：", ":")
    if not day:
        return None
    return {"day": day, "start": start, "end": end, "period": period_for_time(start, end)}


def _normalize_one_schedule(record: object) -> Optional[dict]:
    if isinstance(record, str):
        return parse_schedule_text(record)
    if not isinstance(record, dict):
        return None
    day = canonical_day(record.get("day") or record.get("weekday"))
    start = str(record.get("start") or record.get("start_time") or "")
    end = str(record.get("end") or record.get("end_time") or "")
    if not day or not start or not end:
        return None
    start = start.replace("：", ":")
    end = end.replace("：", ":")
    if not re.match(r"^\d{1,2}:\d{2}$", start) or not re.match(r"^\d{1,2}:\d{2}$", end):
        return None
    period = str(record.get("period") or period_for_time(start, end))
    if period not in {"上午", "下午", "晚上"}:
        period = period_for_time(start, end)
    return {"day": day, "start": start, "end": end, "period": period}


def schedule_matches(
    schedules: Sequence[dict],
    *,
    day: Optional[str] = None,
    day_set: Optional[str] = None,
    period: Optional[str] = None,
) -> bool:
    for slot in schedules:
        slot_day = slot.get("day")
        if day and slot_day != day:
            continue
        if day_set == "工作日" and slot_day not in WEEKDAYS:
            continue
        if day_set == "周末" and slot_day not in WEEKEND:
            continue
        if period and slot.get("period") != period:
            continue
        return True
    return False


def schedule_label(slot: dict) -> str:
    return f"{slot.get('day')}{slot.get('period')}|{slot.get('start')}-{slot.get('end')}"


def period_text(period: str) -> str:
    return period if period in {"上午", "下午", "晚上"} else "时段"

