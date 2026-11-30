from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .models import NormalizedTime
from .normalization import add_days


@dataclass(frozen=True)
class TimeClue:
    start: int
    end: int
    expression: str
    source: str
    date_value: date | None
    offset_days: int | None = None
    reason: str | None = None


_ABSOLUTE_PATTERNS = (
    re.compile(
        r"(?P<year>\d{4})\s*年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*日"
    ),
    re.compile(
        r"(?<!\d)(?P<year>\d{4})[-/.](?P<month>\d{1,2})[-/.](?P<day>\d{1,2})(?!\d)"
    ),
)

_MONTH_DAY_PATTERN = re.compile(r"(?<!\d)(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*日")

_RELATIVE_DAY_PATTERNS = (
    (re.compile(r"前一日|前一天|昨日"), -1, "前一日"),
    (re.compile(r"当日|当天|同日|本日|即日"), 0, "当日"),
    (re.compile(r"次日|翌日|第二天"), 1, "次日"),
    (re.compile(r"第三天|第三日"), 2, "第三日"),
)

_PHASE_PATTERN = re.compile(
    r"镟修后|维修后|处理后|更换后|修复后|复检时|复测时|复查时|"
    r"探伤时|入段时|检查时|发现时|交车前"
)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_time_clues(text: str, base_date: date | None) -> list[TimeClue]:
    clues: list[TimeClue] = []
    consumed: list[tuple[int, int]] = []

    for pattern in _ABSOLUTE_PATTERNS:
        for match in pattern.finditer(text):
            parsed = _safe_date(
                int(match.group("year")),
                int(match.group("month")),
                int(match.group("day")),
            )
            reason = None if parsed else "日期值无效"
            clues.append(
                TimeClue(
                    start=match.start(),
                    end=match.end(),
                    expression=match.group(0),
                    source="absolute",
                    date_value=parsed,
                    reason=reason,
                )
            )
            consumed.append((match.start(), match.end()))

    for match in _MONTH_DAY_PATTERN.finditer(text):
        if any(start <= match.start() < end for start, end in consumed):
            continue
        if base_date is None:
            parsed = None
            reason = "仅有月日，且工单缺少可推断年份的检修日期"
        else:
            parsed = _safe_date(
                base_date.year,
                int(match.group("month")),
                int(match.group("day")),
            )
            reason = None if parsed else "月日值无效"
        clues.append(
            TimeClue(
                start=match.start(),
                end=match.end(),
                expression=match.group(0),
                source="month_day",
                date_value=parsed,
                reason=reason,
            )
        )

    for pattern, offset, expression in _RELATIVE_DAY_PATTERNS:
        for match in pattern.finditer(text):
            if base_date is None:
                parsed = None
                reason = "相对日期缺少工单检修日期作为基准"
            else:
                parsed = add_days(base_date, offset)
                reason = None
            clues.append(
                TimeClue(
                    start=match.start(),
                    end=match.end(),
                    expression=match.group(0),
                    source="relative_day",
                    date_value=parsed,
                    offset_days=offset,
                    reason=reason,
                )
            )

    for match in _PHASE_PATTERN.finditer(text):
        clues.append(
            TimeClue(
                start=match.start(),
                end=match.end(),
                expression=match.group(0),
                source="phase_relative",
                date_value=base_date,
                reason=None if base_date else "相对动作时间缺少工单检修日期作为基准",
            )
        )

    clues.sort(key=lambda clue: (clue.start, -(clue.end - clue.start)))
    return clues


def _choose_clue(clues: list[TimeClue], position: int) -> TimeClue | None:
    preceding = [clue for clue in clues if clue.end <= position]
    if preceding:
        return max(preceding, key=lambda clue: (clue.end, clue.start))
    following = [clue for clue in clues if clue.start >= position]
    if following:
        return min(following, key=lambda clue: (clue.start, clue.end))
    return None


def normalize_time(
    sentence_text: str,
    target_position: int,
    base_date: date | None,
    *,
    missing_reason: str | None = None,
    reference_date: date | None = None,
) -> NormalizedTime:
    """把事件所在句的时间线索归一到日级时间轴。

    target_position 是事件在 sentence_text 中的字符位置。优先使用该位置之前
    最近的时间线索，其次使用同一句之后最近的时间线索。
    """
    clues = find_time_clues(sentence_text, base_date)
    chosen = _choose_clue(clues, target_position)

    if chosen is None:
        if base_date is None:
            return NormalizedTime(
                date_value=None,
                precision="unknown",
                source="unknown",
                reason=missing_reason or "叙述和工单均未提供可用时间",
            )
        return NormalizedTime(
            date_value=base_date,
            precision="day",
            source="work_order_date",
            expression=None,
            reason="叙述中未出现独立时间线索，按工单检修日期归一化",
        )

    chosen_date = chosen.date_value
    if chosen.source == "relative_day" and reference_date is not None:
        chosen_date = add_days(reference_date, chosen.offset_days or 0)
    if chosen.source == "phase_relative" and reference_date is not None:
        chosen_date = reference_date

    if chosen_date is None:
        return NormalizedTime(
            date_value=None,
            precision="unknown",
            source=chosen.source,
            expression=chosen.expression,
            reason=chosen.reason,
        )

    conflicting = {
        clue.date_value
        for clue in clues
        if clue.date_value is not None
        and clue.source in {"absolute", "month_day", "relative_day"}
        and clue.end <= target_position
        and clue.start
        >= max(
            sentence_text.rfind("，", 0, target_position),
            sentence_text.rfind(",", 0, target_position),
            sentence_text.rfind("：", 0, target_position),
            sentence_text.rfind(":", 0, target_position),
        )
        + 1
    }
    if len(conflicting) > 1:
        formatted = "、".join(sorted(value.isoformat() for value in conflicting))
        return NormalizedTime(
            date_value=None,
            precision="unknown",
            source="conflict",
            expression=chosen.expression,
            reason=f"同一事件附近存在相互矛盾的时间线索：{formatted}",
        )

    if (
        base_date is not None
        and chosen.source in {"absolute", "month_day"}
        and chosen_date < base_date
    ):
        return NormalizedTime(
            date_value=None,
            precision="unknown",
            source="conflict",
            expression=chosen.expression,
            reason=(
                f"叙述日期 {chosen_date.isoformat()} 早于工单检修日期 "
                f"{base_date.isoformat()}，无法确认事件先后"
            ),
        )

    phase = chosen.expression if chosen.source == "phase_relative" else None
    return NormalizedTime(
        date_value=chosen_date,
        precision="day",
        source=chosen.source,
        expression=chosen.expression,
        phase=phase,
    )
