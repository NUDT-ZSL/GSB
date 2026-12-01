"""Rule-based recognition and anchor-based normalization of time expressions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from .dates import (
    add_days,
    add_months,
    closed_day_interval,
    DateInterval,
    month_bounds,
    parse_cn_number,
    parse_month,
    republic_year_to_gregorian,
    year_bounds,
)

CN_NUM = r"(?:\d{1,4}|[〇零一二两三四五六七八九十]{1,4})"
MONTH_VALUE = r"(?:\d{1,2}|[〇零一二两三四五六七八九十]{1,3}|正|腊)"
DAY_VALUE = (
    r"(?:初\s*(?:\d{1,2}|[〇零一二两三四五六七八九十]{1,3})"
    r"|(?:\d{1,2}|[〇零一二两三四五六七八九十]{1,3})"
    r"|既望|望|朔)"
)
PERIOD_WORDS = (
    r"凌晨|早晨|早上|清晨|上午|中午|午后|下午|傍晚|晚间|晚上|夜间|夜里"
)
CLOCK_VALUE = (
    r"(?:[一二三四五六七八九十两\d]{1,3}\s*(?:点|时|：|:)\s*"
    r"[一二三四五六七八九十\d]{0,3}\s*分?)?"
)
TIME_SUFFIX = (
    rf"(?:\s*(?P<period>{PERIOD_WORDS})?\s*(?P<clock>{CLOCK_VALUE})?)?"
)


@dataclass(frozen=True)
class ReadingText:
    """Clean OCR reading text with a map back to raw block characters."""

    raw: str
    text: str
    raw_indices: tuple[int, ...]

    @classmethod
    def from_raw(cls, raw: str) -> "ReadingText":
        chars: list[str] = []
        indices: list[int] = []
        for index, char in enumerate(raw):
            if char.isspace():
                continue
            chars.append(char)
            indices.append(index)
        return cls(raw=raw, text="".join(chars), raw_indices=tuple(indices))

    def raw_span(self, start: int, end: int) -> tuple[int, int]:
        return self.raw_indices[start], self.raw_indices[end - 1] + 1

    def line_col(self, raw_index: int) -> tuple[int, int]:
        line = self.raw.count("\n", 0, raw_index) + 1
        last_newline = self.raw.rfind("\n", 0, raw_index)
        return line, raw_index - last_newline


def split_sentences(text: str) -> list[dict[str, Any]]:
    """Split on Chinese terminal/semicolon punctuation while keeping offsets."""
    sentences: list[dict[str, Any]] = []
    start = 0
    for match in re.finditer(r"[。！？；;]", text):
        end = match.end()
        sentences.append({"start": start, "end": end, "text": text[start:end]})
        start = end
    if start < len(text):
        sentences.append({"start": start, "end": len(text), "text": text[start:]})
    return sentences


_PATTERN_SPECS: list[tuple[str, str]] = [
    (
        "absolute_full_date",
        rf"(?P<era>民国)?\s*(?P<year>{CN_NUM})\s*年\s*"
        rf"(?P<month>{MONTH_VALUE})\s*月\s*(?P<day>{DAY_VALUE})\s*日?"
        rf"{TIME_SUFFIX}",
    ),
    (
        "absolute_year",
        rf"(?P<era>民国)?\s*(?P<year>{CN_NUM})\s*年"
        rf"(?!\s*{MONTH_VALUE}\s*月)",
    ),
    (
        "month_day",
        rf"(?P<month>{MONTH_VALUE})\s*月\s*(?P<day>{DAY_VALUE})\s*日?"
        rf"{TIME_SUFFIX}",
    ),
    (
        "bare_day",
        rf"(?P<day>{DAY_VALUE})\s*日{TIME_SUFFIX}",
    ),
    (
        "relative_day",
        r"(?P<base>大前日|大后天|前天|前日|昨天|昨日|昨儿|今天|今日|"
        r"本日|今朝|明天|明日|次日|翌日|后天|后日)"
        + TIME_SUFFIX,
    ),
    (
        "relative_month",
        r"(?P<month_rel>本月|这个月|当月|上月|上个月|前月|下月|下个月)"
        rf"\s*(?P<day>{DAY_VALUE})?\s*日?{TIME_SUFFIX}",
    ),
    (
        "relative_year",
        r"(?P<year_rel>客岁|去岁|去年|上年|旧年|前年|今年|本年|本年度|明年)",
    ),
    (
        "vague_period",
        r"(?P<vague>月初|月中|月末|月底|年初|年底|岁末|近日|最近|日前|前些日子)",
    ),
    (
        "sexagenary_day",
        r"(?P<sexagenary>[甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥])日?",
    ),
    (
        "day_period_only",
        rf"(?P<period_only>{PERIOD_WORDS})",
    ),
]

PATTERNS = [(pattern_id, re.compile(pattern)) for pattern_id, pattern in _PATTERN_SPECS]


def _parse_day_token(token: str) -> tuple[Optional[int], str]:
    if token == "既望":
        return 16, "“既望”按旧式月相表述取十六日；生成日粒度闭区间 [D,D]"
    if token == "望":
        return 15, "“望”按十五日处理；生成日粒度闭区间 [D,D]"
    if token == "朔":
        return 1, "“朔”按初一日处理；生成日粒度闭区间 [D,D]"
    plain = token[1:] if token.startswith("初") else token
    day = parse_cn_number(plain)
    rule = "中文序数日结合目标月天数校验；日粒度闭区间上下界相同"
    return day, rule


def _select_candidates(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove overlapping recognizer hits, preferring the longest full phrase."""
    ordered = sorted(
        matches,
        key=lambda item: (item["start"], -(item["end"] - item["start"]), item["priority"]),
    )
    clusters: list[list[dict[str, Any]]] = []
    cluster_end = -1
    for candidate in ordered:
        if not clusters or candidate["start"] > cluster_end:
            clusters.append([candidate])
            cluster_end = candidate["end"]
        else:
            clusters[-1].append(candidate)
            cluster_end = max(cluster_end, candidate["end"])

    selected: list[dict[str, Any]] = []
    for cluster in clusters:
        winner = max(
            cluster,
            key=lambda item: (item["end"] - item["start"], -item["priority"]),
        )
        selected.append(winner)
    return sorted(selected, key=lambda item: item["start"])


def detect_time_mentions(
    block: dict[str, Any],
    reading: ReadingText,
    sentences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for priority, (pattern_id, regex) in enumerate(PATTERNS):
        for match in regex.finditer(reading.text):
            groups = {
                key: value
                for key, value in match.groupdict().items()
                if value is not None
            }
            sentence_index = next(
                (
                    index
                    for index, sentence in enumerate(sentences)
                    if sentence["start"] <= match.start() < sentence["end"]
                ),
                -1,
            )
            raw_start, raw_end = reading.raw_span(match.start(), match.end())
            raw_line, raw_col = reading.line_col(raw_start)
            candidates.append(
                {
                    "block_id": block["block_id"],
                    "surface": match.group(0),
                    "pattern_id": pattern_id,
                    "start": match.start(),
                    "end": match.end(),
                    "raw_start": raw_start,
                    "raw_end": raw_end,
                    "raw_line": raw_line,
                    "raw_column": raw_col,
                    "sentence_index": sentence_index,
                    "sentence": sentences[sentence_index]["text"] if sentence_index >= 0 else "",
                    "groups": groups,
                    "priority": priority,
                }
            )
    return _select_candidates(candidates)


def _unconverted(reason: str, time_type: str, category: str,
                  anchor: Optional[dict[str, Any]]) -> dict[str, Any]:
    return {
        "time_type": time_type,
        "time_category": category,
        "conversion_status": "unconverted",
        "date_start": None,
        "date_end": None,
        "granularity": None,
        "anchor_issue_id": (anchor or {}).get("issue_id"),
        "anchor_publish_date": None,
        "offset_direction": None,
        "offset_unit": None,
        "offset_amount": None,
        "offset_signed": None,
        "offset_description": None,
        "interval_boundary_rule": None,
        "time_qualifier": None,
        "conversion_reason": reason,
    }


def normalize_mention(mention: dict[str, Any],
                     anchor: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Convert one detected mention using the issue publication date only."""
    pattern_id = mention["pattern_id"]
    groups = mention["groups"]
    qualifier = "".join(
        part for part in (groups.get("period"), groups.get("clock")) if part
    ) or None

    if not anchor or anchor.get("status") != "ok" or not anchor.get("publish_date"):
        reason = (anchor or {}).get("reason") or "刊期基准缺失"
        return _unconverted(
            f"未换算：{reason}；刊物出版日期是唯一换算锚点",
            pattern_id,
            "anchor_missing",
            anchor,
        )

    base = date.fromisoformat(anchor["publish_date"])
    anchor_fields = {
        "anchor_issue_id": anchor.get("issue_id"),
        "anchor_publish_date": anchor["publish_date"],
    }

    if pattern_id == "absolute_full_date":
        era = groups.get("era")
        year_number = parse_cn_number(groups["year"])
        month = parse_month(groups["month"])
        day, day_rule = _parse_day_token(groups["day"])
        if year_number is None or month is None or day is None or not 1 <= month <= 12:
            result = _unconverted("绝对日期的年/月/日数字无法解析", pattern_id, "absolute", anchor)
            result["time_qualifier"] = qualifier
            return result
        if era == "民国":
            year = republic_year_to_gregorian(year_number)
            direction = "absolute_republic_era"
            offset_desc = f"民国{year_number}年按民国元年=1912年换算为公元{year}年（年偏移 +1911）"
        else:
            year = year_number
            direction = "absolute_gregorian"
            offset_desc = f"公元纪年 {year} 年，直接使用"
        try:
            event_day = date(year, month, day)
        except ValueError as exc:
            result = _unconverted(f"绝对日期不存在：{exc}", pattern_id, "absolute", anchor)
            result["time_qualifier"] = qualifier
            return result
        interval = closed_day_interval(
            event_day,
            f"绝对日粒度闭区间 [{event_day.isoformat()}, {event_day.isoformat()}]；{day_rule}",
        )
        return {
            "time_type": "republic_absolute_date" if era == "民国" else "gregorian_absolute_date",
            "time_category": "absolute",
            "conversion_status": "converted",
            **interval.as_dict(),
            **anchor_fields,
            "offset_direction": direction,
            "offset_unit": "era_year",
            "offset_amount": 1911 if era == "民国" else 0,
            "offset_signed": 1911 if era == "民国" else 0,
            "offset_description": offset_desc,
            "time_qualifier": qualifier,
            "conversion_reason": None,
        }

    if pattern_id == "absolute_year":
        era = groups.get("era")
        year_number = parse_cn_number(groups["year"])
        if year_number is None:
            return _unconverted("纪年年份数字无法解析", pattern_id, "era", anchor)
        if era == "民国":
            year = republic_year_to_gregorian(year_number)
            direction = "absolute_republic_era"
            offset_desc = f"民国{year_number}年换算为公元{year}年（+1911），区间取该公历年首尾"
            offset_signed = 1911
        else:
            year = year_number
            direction = "absolute_gregorian"
            offset_desc = f"公元{year}年，区间取该年首尾"
            offset_signed = 0
        start, end = year_bounds(year)
        return {
            "time_type": "republic_year" if era == "民国" else "gregorian_year",
            "time_category": "era",
            "conversion_status": "converted",
            "date_start": start.isoformat(),
            "date_end": end.isoformat(),
            "granularity": "year",
            "interval_boundary_rule": f"纪年粒度闭区间 [{start.isoformat()}, {end.isoformat()}]，上界为12月31日",
            **anchor_fields,
            "offset_direction": direction,
            "offset_unit": "era_year",
            "offset_amount": abs(offset_signed),
            "offset_signed": offset_signed,
            "offset_description": offset_desc,
            "time_qualifier": None,
            "conversion_reason": None,
        }

    if pattern_id == "month_day":
        month = parse_month(groups["month"])
        day, day_rule = _parse_day_token(groups["day"])
        if month is None or day is None or not 1 <= month <= 12:
            return _unconverted("无年份月日无法解析", pattern_id, "absolute", anchor)
        try:
            event_day = date(base.year, month, day)
        except ValueError as exc:
            return _unconverted(f"以基准年 {base.year} 校验月日失败：{exc}", pattern_id, "absolute", anchor)
        interval = closed_day_interval(
            event_day,
            f"无年纪月日以刊期出版年 {base.year} 为年锚；{day_rule}；闭区间上下界均为 {event_day.isoformat()}",
        )
        return {
            "time_type": "month_day_with_issue_year",
            "time_category": "absolute_anchored",
            "conversion_status": "converted",
            **interval.as_dict(),
            **anchor_fields,
            "offset_direction": "same_issue_year",
            "offset_unit": "month_day",
            "offset_amount": 0,
            "offset_signed": 0,
            "offset_description": f"取出版日期所在年 {base.year} 的 {month}月{day}日",
            "time_qualifier": qualifier,
            "conversion_reason": None,
        }

    if pattern_id == "bare_day":
        day, day_rule = _parse_day_token(groups["day"])
        if day is None:
            return _unconverted("裸日序无法解析", pattern_id, "relative", anchor)
        try:
            event_day = date(base.year, base.month, day)
        except ValueError as exc:
            return _unconverted(f"裸日序结合基准年月校验失败：{exc}", pattern_id, "relative", anchor)
        interval = closed_day_interval(
            event_day,
            f"仅载日序，取基准出版年月 {base.year}-{base.month:02d}；{day_rule}",
        )
        return {
            "time_type": "bare_day_in_issue_month",
            "time_category": "relative",
            "conversion_status": "converted",
            **interval.as_dict(),
            **anchor_fields,
            "offset_direction": "same_issue_month",
            "offset_unit": "day",
            "offset_amount": 0,
            "offset_signed": 0,
            "offset_description": f"取基准月 {base.month} 的第 {day} 日",
            "time_qualifier": qualifier,
            "conversion_reason": None,
        }

    if pattern_id == "relative_day":
        offsets = {
            "大前日": -3, "大前天": -3, "前日": -2, "前天": -2,
            "昨天": -1, "昨日": -1, "昨儿": -1,
            "今天": 0, "今日": 0, "本日": 0, "今朝": 0,
            "明天": 1, "明日": 1, "次日": 1, "翌日": 1,
            "后天": 2, "后日": 2,
        }
        delta = offsets[groups["base"]]
        event_day = add_days(base, delta)
        direction = "past" if delta < 0 else "future" if delta > 0 else "current"
        interval = closed_day_interval(
            event_day,
            f"相对日偏移闭区间：基准出版日 {base.isoformat()} 偏移 {delta:+d} 日，[D,D]",
        )
        return {
            "time_type": "relative_day",
            "time_category": "relative",
            "conversion_status": "converted",
            **interval.as_dict(),
            **anchor_fields,
            "offset_direction": direction,
            "offset_unit": "day",
            "offset_amount": abs(delta),
            "offset_signed": delta,
            "offset_description": f"“{groups['base']}”相对于出版日期偏移 {delta:+d} 个自然日",
            "time_qualifier": qualifier,
            "conversion_reason": None,
        }

    if pattern_id == "relative_month":
        month_offsets = {
            "本月": 0, "这个月": 0, "当月": 0,
            "上月": -1, "上个月": -1, "前月": -1,
            "下月": 1, "下个月": 1,
        }
        delta = month_offsets[groups["month_rel"]]
        target_base = add_months(base, delta)
        year, month = target_base.year, target_base.month
        direction = "past" if delta < 0 else "future" if delta > 0 else "current"
        day_token = groups.get("day")
        if day_token:
            day, day_rule = _parse_day_token(day_token)
            if day is None:
                return _unconverted(f"月份内日序“{day_token}”无法解析", pattern_id, "relative", anchor)
            try:
                event_day = date(year, month, day)
            except ValueError as exc:
                return _unconverted(
                    f"“{groups['month_rel']} {day_token}”超出目标月天数：{exc}",
                    pattern_id, "relative", anchor,
                )
            last_day = calendar_month_days(year, month)
            interval = closed_day_interval(
                event_day,
                f"相对月序数日闭区间：目标月 {year}-{month:02d} 有 {last_day} 天；"
                f"偏移 {delta:+d} 个月；{day_rule}；上下界均为 {event_day.isoformat()}",
            )
        else:
            start, end = month_bounds(year, month)
            interval = DateInterval(
                start,
                end,
                "month",
                f"相对月份闭区间 [{start.isoformat()}, {end.isoformat()}]；"
                f"以出版月偏移 {delta:+d} 个月后取该月首日至末日",
            )
        result = {
            "time_type": "relative_month_day" if day_token else "relative_month",
            "time_category": "relative",
            "conversion_status": "converted",
            **interval.as_dict(),
            **anchor_fields,
            "offset_direction": direction,
            "offset_unit": "month",
            "offset_amount": abs(delta),
            "offset_signed": delta,
            "offset_description": f"“{groups['month_rel']}”相对于出版月偏移 {delta:+d} 个自然月",
            "time_qualifier": qualifier,
            "conversion_reason": None,
        }
        if day_token:
            result["interval_boundary_rule"] = interval.rule
        return result

    if pattern_id == "relative_year":
        year_offsets = {
            "客岁": -1, "去岁": -1, "去年": -1, "上年": -1, "旧年": -1,
            "前年": -2,
            "今年": 0, "本年": 0, "本年度": 0,
            "明年": 1,
        }
        delta = year_offsets[groups["year_rel"]]
        year = base.year + delta
        start, end = year_bounds(year)
        direction = "past" if delta < 0 else "future" if delta > 0 else "current"
        return {
            "time_type": "relative_year",
            "time_category": "relative",
            "conversion_status": "converted",
            "date_start": start.isoformat(),
            "date_end": end.isoformat(),
            "granularity": "year",
            "interval_boundary_rule": f"相对年份闭区间 [{start.isoformat()}, {end.isoformat()}]；偏移 {delta:+d} 年后取公历年首尾",
            **anchor_fields,
            "offset_direction": direction,
            "offset_unit": "year",
            "offset_amount": abs(delta),
            "offset_signed": delta,
            "offset_description": f"“{groups['year_rel']}”相对于出版年 {base.year} 偏移 {delta:+d} 年",
            "time_qualifier": None,
            "conversion_reason": None,
        }

    if pattern_id == "vague_period":
        vague = groups["vague"]
        if vague in ("月初",):
            start = date(base.year, base.month, 1)
            end = date(base.year, base.month, min(10, calendar_month_days(base.year, base.month)))
            rule = "“月初”按上旬闭区间 [1日,10日] 取界"
            granularity = "dekad"
        elif vague == "月中":
            start = date(base.year, base.month, 11)
            end = date(base.year, base.month, min(20, calendar_month_days(base.year, base.month)))
            rule = "“月中”按中旬闭区间 [11日,20日] 取界"
            granularity = "dekad"
        elif vague in ("月末", "月底"):
            last = calendar_month_days(base.year, base.month)
            start = date(base.year, base.month, 21)
            end = date(base.year, base.month, last)
            rule = f"“{vague}”按下旬闭区间 [21日,{last}日] 取界"
            granularity = "dekad"
        elif vague in ("年初",):
            start, end = date(base.year, 1, 1), date(base.year, 1, 31)
            rule = "“年初”按1月闭区间取界"
            granularity = "month"
        elif vague in ("年底", "岁末"):
            start, end = date(base.year, 12, 1), date(base.year, 12, 31)
            rule = f"“{vague}”按12月闭区间取界"
            granularity = "month"
        elif vague == "日前":
            start, end = add_days(base, -3), base
            rule = "“日前”按基准日前3日至基准日的近似闭区间处理"
            granularity = "day_range_approx"
        else:
            start, end = add_days(base, -7), base
            rule = f"“{vague}”按基准日前7日至基准日的近似闭区间处理"
            granularity = "day_range_approx"
        return {
            "time_type": "vague_period",
            "time_category": "relative_vague",
            "conversion_status": "converted",
            "date_start": start.isoformat(),
            "date_end": end.isoformat(),
            "granularity": granularity,
            "interval_boundary_rule": rule,
            **anchor_fields,
            "offset_direction": "past",
            "offset_unit": "range",
            "offset_amount": None,
            "offset_signed": None,
            "offset_description": f"以出版日期 {base.isoformat()} 为右端点构造近似区间",
            "time_qualifier": None,
            "conversion_reason": None,
            "approximate": True,
        }

    if pattern_id == "sexagenary_day":
        return _unconverted(
            "识别到干支日“" + mention["surface"] + "”，但干支-公历换算需要独立历表；"
            "本工作台不凭规则猜测，保留为未解析时间说法",
            "sexagenary_day",
            "traditional_calendar",
            anchor,
        )

    if pattern_id == "day_period_only":
        result = _unconverted(
            f"“{mention['surface']}”只是日内时段，缺少可唯一确定日期的日锚点；"
            "它可作为事件的时段修饰并由邻近日期锚点绑定，但该时间条目不单独归一",
            "day_period_only",
            "time_of_day",
            anchor,
        )
        result["time_qualifier"] = mention["surface"]
        return result

    return _unconverted(f"未实现的时间模式：{pattern_id}", pattern_id, "unknown", anchor)


def calendar_month_days(year: int, month: int) -> int:
    import calendar

    return calendar.monthrange(year, month)[1]
