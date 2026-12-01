"""Lightweight Chinese news event extraction and time-anchor binding."""

from __future__ import annotations

import re
from typing import Any

from .time_parser import ReadingText


KNOWN_PERSONS = [
    "王斐然", "周静涵", "林晓舟", "周崇礼", "赵德海", "孙伯衡", "马文魁",
]

LOCATION_LEXICON = [
    "北平故宫太和殿", "故宫太和殿", "北平", "太和殿", "新华门", "东长安街",
    "师范大学", "保定城外棉业仓库", "棉业仓库", "保定城外", "保定",
    "漳河上游大名县段", "漳河大名段", "大名县段", "大名县", "漳河",
    "天津商会", "天津", "省城东门粮店", "东门粮店", "省城东门", "省城",
    "上海路", "河北",
]

COMMON_SURNAMES = set(
    "王李张刘陈杨赵黄周吴徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭"
    "曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾"
    "夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃"
    "武戴莫孔向汤"
)

ROLE_STOP_CHARS = set("学生代表局委员长干事执事仓主县市区省部院会党团")

EVENT_RULES: list[tuple[str, list[str]]] = [
    ("堤防决口", ["堤岸溃决", "堤防溃决", "河堤决口", "溃决", "决口", "决堤", "冰塞", "冰凌壅塞"]),
    ("防汛堵口", ["赴险堵口", "加紧堵口", "堵口", "堵截", "抢险", "抢修", "督率民夫", "率民夫", "指挥"]),
    ("水灾赈济安置", ["发放赈粮", "赈粮", "赈济", "安置灾民", "灾民", "携粮款", "粮款", "抵达", "收容"]),
    ("火灾发生", ["火灾案", "火灾", "失火", "起火", "火警", "着火", "火光烛天", "火光", "火患"]),
    ("火灾扑救", ["扑救", "救火", "灭火", "抢救货物", "抢救", "施救", "率工友"]),
    ("火灾调查善后", ["查验起火原因", "陈述扑救经过", "调查委员会", "查验", "调查", "报官", "求偿", "油灯", "倾倒"]),
    ("消防议事", ["消防会", "议设消防", "会议设", "列席提议", "提议购置", "购置水龙", "商会议"]),
    ("抗敌集会游行", ["抗敌集会", "集会", "集合", "游行", "通电", "口号", "抗议", "宣战", "高呼"]),
    ("集会劝导处置", ["到场规劝", "规劝", "劝导", "召集各校负责人", "召集", "谈话", "劝止"]),
    ("募捐支援", ["募捐", "捐钱", "捐物", "捐助", "代收", "支援"]),
    ("商业开张", ["开分号", "开张", "招商", "九折"]),
    ("新闻报道统计", ["续报", "统计", "月报", "消息", "电讯"]),
]

META_SEGMENT_PATTERN = re.compile(r"^(据|本报|本栏|据悉|据称|据.*?统计)")


def extract_title(raw_text: str) -> str | None:
    match = re.search(r"【([^】]+)】", raw_text)
    return match.group(1).strip() if match else None


def _is_plausible_name(name: str) -> bool:
    if not 2 <= len(name) <= 3:
        return False
    if name[0] not in COMMON_SURNAMES:
        return False
    return not any(char in ROLE_STOP_CHARS for char in name[1:])


def extract_persons(text: str) -> list[str]:
    found: list[str] = []

    def add(name: str | None) -> None:
        if name and name not in found:
            found.append(name)

    for name in KNOWN_PERSONS:
        if name in text:
            add(name)

    title_before = re.compile(
        r"(?:[一-龥]{0,12}?(?:县长|市长|省长|委员长|委员|局长|干事|执事|"
        r"仓主|代表|主任|教授|校长|先生|女士|工友))([一-龥]{2,3})"
    )
    for match in title_before.finditer(text):
        name = match.group(1)
        if _is_plausible_name(name):
            add(name)

    name_before_title = re.compile(
        r"([一-龥]{2,3})(?=(?:县长|市长|省长|委员|局长|干事|执事|仓主|代表|主任|教授|校长))"
    )
    for match in name_before_title.finditer(text):
        name = match.group(1)
        if _is_plausible_name(name):
            add(name)
    return found


def extract_locations(text: str) -> list[str]:
    found: list[str] = []

    def add(location: str) -> None:
        location = location.strip("在在于至到往从赴经沿由")
        if len(location) >= 2 and location not in found:
            found.append(location)

    for location in sorted(LOCATION_LEXICON, key=len, reverse=True):
        if location in text:
            add(location)

    generic = re.compile(
        r"[一-龥]{1,10}?(?:省|市|县|区|镇|村|街|路|门|河|湖|堤|岸|殿|堂|"
        r"大学|学院|仓库|粮店|码头|车站|段|城|关|口|城外|上游|下游)"
    )
    for match in generic.finditer(text):
        candidate = match.group(0)
        if any(marker in candidate for marker in ("救济会", "委员会", "商会", "政府")):
            continue
        add(candidate)
    return found


def _split_segments(sentence: dict[str, Any], reading: ReadingText) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    sentence_text = sentence["text"]
    absolute_start = sentence["start"]
    cursor = absolute_start
    for match in re.finditer(r"[，,；;：:。！？!?、】]", sentence_text):
        segment_start = cursor
        segment_end = absolute_start + match.start()
        if segment_end > segment_start:
            segments.append(
                {
                    "text": reading.text[segment_start:segment_end],
                    "start": segment_start,
                    "end": segment_end,
                }
            )
        cursor = absolute_start + match.end()
    if cursor < sentence["end"]:
        segments.append(
            {"text": reading.text[cursor:sentence["end"]], "start": cursor, "end": sentence["end"]}
        )
    return segments


def _span_distance(first: dict[str, int], second: dict[str, int]) -> int:
    if first["start"] < second["end"] and second["start"] < first["end"]:
        return 0
    if first["end"] <= second["start"]:
        return second["start"] - first["end"]
    return first["start"] - second["end"]


def _anchor_sort_key(mention: dict[str, Any]) -> tuple[int, int]:
    granularity_rank = {
        "day": 0,
        "bare_day_in_issue_month": 0,
        "day_range_approx": 2,
        "dekad": 1,
        "month": 2,
        "year": 3,
    }
    status_rank = 0 if mention.get("conversion_status") == "converted" else 1
    gran = granularity_rank.get(mention.get("granularity") or "", 4)
    return status_rank, gran


def _bind_anchors(
    segment: dict[str, Any],
    sentence_index: int,
    sentences: list[dict[str, Any]],
    mentions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    def with_context(anchors: list[dict[str, Any]], method: str) -> tuple[list[dict[str, Any]], str]:
        if any(mention.get("conversion_status") == "converted" for mention in anchors):
            return anchors, method
        date_like_unresolved = any(
            mention.get("conversion_status") != "converted"
            and mention.get("pattern_id") not in {"day_period_only"}
            for mention in anchors
        )
        if date_like_unresolved:
            return anchors, f"{method}_unresolved"
        existing = {mention.get("time_id") for mention in anchors}
        context = [
            mention
            for mention in _nearest_context_mentions(segment, sentence_index, sentences, mentions, limit=3)
            if mention.get("time_id") not in existing
        ]
        if context:
            return anchors + context[:2], f"{method}_with_context"
        return anchors, method

    overlapping = [
        mention for mention in mentions
        if mention["start"] < segment["end"] and segment["start"] < mention["end"]
    ]
    if overlapping:
        overlapping.sort(key=lambda item: item["start"])
        date_capable_unconverted = [
            mention for mention in overlapping
            if mention.get("conversion_status") != "converted"
            and mention.get("pattern_id") not in {"day_period_only"}
        ]
        if date_capable_unconverted:
            return with_context(overlapping, "direct_clause")
        return with_context(overlapping, "direct_clause")

    same_sentence = [m for m in mentions if m.get("sentence_index") == sentence_index]
    if same_sentence:
        same_sentence.sort(key=lambda m: _span_distance(segment, m))
        return with_context(same_sentence[:3], "same_sentence")

    adjacent = [
        m for m in mentions
        if m.get("sentence_index") in {sentence_index - 1, sentence_index + 1}
    ]
    if adjacent:
        adjacent.sort(key=lambda m: _span_distance(segment, m))
        return with_context(adjacent[:3], "adjacent_sentence")

    if mentions:
        ordered = sorted(mentions, key=lambda m: _span_distance(segment, m))
        return with_context(ordered[:3], "block_context")
    return [], "no_anchor"


def _nearest_context_mentions(
    segment: dict[str, Any],
    sentence_index: int,
    sentences: list[dict[str, Any]],
    mentions: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    candidates = [m for m in mentions if m.get("sentence_index") != sentence_index]
    candidates.sort(key=lambda m: _span_distance(segment, m))
    return candidates[:limit]


def _classify_segment(segment_text: str) -> tuple[str | None, list[str], list[str], list[str]]:
    matched_types: list[str] = []
    keywords: list[str] = []
    for event_type, rule_keywords in EVENT_RULES:
        hits = [keyword for keyword in rule_keywords if keyword in segment_text]
        if hits:
            matched_types.append(event_type)
            keywords.extend(hits)
    if not matched_types:
        return None, [], [], []
    primary = matched_types[0]
    if primary == "新闻报道统计" and META_SEGMENT_PATTERN.match(segment_text):
        stronger = [item for item in matched_types if item != "新闻报道统计"]
        if not stronger:
            return None, [], [], []
        primary = stronger[0]
        matched_types = stronger
    action_phrases: list[str] = []
    for keyword in dict.fromkeys(keywords):
        position = segment_text.find(keyword)
        if position < 0:
            continue
        left = max(0, position - 5)
        right = min(len(segment_text), position + len(keyword) + 10)
        phrase = segment_text[left:right].strip()
        if phrase and phrase not in action_phrases:
            action_phrases.append(phrase)
    return primary, matched_types, list(dict.fromkeys(keywords)), action_phrases


def extract_events(
    block: dict[str, Any],
    reading: ReadingText,
    sentences: list[dict[str, Any]],
    mentions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    title = extract_title(block.get("text", ""))
    events: list[dict[str, Any]] = []
    segment_serial = 0
    for sentence_index, sentence in enumerate(sentences):
        segments = _split_segments(sentence, reading)
        for segment in segments:
            if segment["text"].lstrip().startswith("【"):
                continue
            event_type, matched_types, keywords, action_phrases = _classify_segment(segment["text"])
            if event_type is None:
                continue
            segment_serial += 1
            bound_mentions, binding_method = _bind_anchors(
                segment, sentence_index, sentences, mentions
            )
            unique_anchors: list[dict[str, Any]] = []
            seen_anchor_ids: set[str] = set()
            for mention in bound_mentions:
                anchor_id = mention.get("time_id")
                if anchor_id and anchor_id not in seen_anchor_ids:
                    seen_anchor_ids.add(anchor_id)
                    unique_anchors.append(mention)

            converted = [m for m in unique_anchors if m.get("conversion_status") == "converted"]
            if converted:
                primary_anchor = sorted(converted, key=_anchor_sort_key)[0]
                time_status = "converted"
            elif unique_anchors:
                primary_anchor = unique_anchors[0]
                time_status = "unresolved"
            else:
                primary_anchor = None
                time_status = "no_anchor"

            raw_start, raw_end = reading.raw_span(segment["start"], segment["end"])
            raw_line, raw_col = reading.line_col(raw_start)
            context_text = sentence["text"]
            if title:
                context_text = f"{title}。{context_text}"
            persons = extract_persons(context_text)
            locations = extract_locations(context_text)

            events.append(
                {
                    "block_id": block["block_id"],
                    "sentence_index": sentence_index,
                    "sentence_id": f"{block['block_id']}#S{sentence_index + 1:02d}",
                    "segment_index": segment_serial,
                    "text": segment["text"],
                    "sentence_text": sentence["text"],
                    "title": title,
                    "event_type": event_type,
                    "matched_event_types": matched_types,
                    "event_keywords": keywords,
                    "persons": persons,
                    "locations": locations,
                    "action_phrases": action_phrases or [segment["text"]],
                    "action_verbs": keywords,
                    "time_anchor_ids": [m.get("time_id") for m in unique_anchors if m.get("time_id")],
                    "primary_time_anchor_id": primary_anchor.get("time_id") if primary_anchor else None,
                    "time_status": time_status,
                    "time_interval": (
                        {
                            "date_start": primary_anchor.get("date_start"),
                            "date_end": primary_anchor.get("date_end"),
                            "granularity": primary_anchor.get("granularity"),
                            "anchor_publish_date": primary_anchor.get("anchor_publish_date"),
                        }
                        if primary_anchor and primary_anchor.get("conversion_status") == "converted"
                        else None
                    ),
                    "anchor_binding": binding_method,
                    "source_coordinates": {
                        "source_file": block.get("source_file"),
                        "block_id": block["block_id"],
                        "sentence_id": f"{block['block_id']}#S{sentence_index + 1:02d}",
                        "char_start": segment["start"],
                        "char_end": segment["end"],
                        "raw_char_start": raw_start,
                        "raw_char_end": raw_end,
                        "raw_line": raw_line,
                        "raw_column": raw_col,
                        "bbox": block.get("bbox"),
                    },
                }
            )
    return events
