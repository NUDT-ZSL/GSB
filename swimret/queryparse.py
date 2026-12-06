"""教练检索描述解析。

把混合了泳姿词、周期短语、计时/划频阈值与转身词的自然语言描述
拆成三类结构化槽位，并保留未被吸收的残余片段；空描述或无任何
可执行条件时返回 E_QUERY 并原样保留描述。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from .vocab import (
    STROKE_ALIASES,
    STROKE_ZH,
    alias_key,
    canonical_segment,
    cn_number,
    norm_text,
)


class QueryParseError(Exception):
    def __init__(self, raw_text: str, residual: list[str]):
        self.raw_text = raw_text
        self.residual = residual
        super().__init__(f"E_QUERY: {raw_text!r} residual={residual}")

    def envelope(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": "E_QUERY",
                "message": "检索描述为空或未给出任何可执行条件（泳姿/周期/计时/转身）",
                "raw_text": self.raw_text,
                "residual": self.residual,
            },
        }


_NUM = r"\d+(?:\.\d+)?"

_CYCLE_PATTERNS = [
    re.compile(r"第\s*(?P<v>\d{1,4}|[一二两三四五六七八九十〇零]{1,3})\s*个?\s*(?:动作)?周期"),
    re.compile(r"周期\s*(?P<v>\d{1,4}|[一二两三四五六七八九十]{1,3})"),
    re.compile(r"cycle[\s\-_]?(?P<v>\d{1,4})", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])C(?P<v>\d{1,3})(?![0-9])"),
]

_SEG_DISTANCE_UNIT_RE = re.compile(
    r"(?P<seg>\d+(?:\.\d+)?)\s*(?P<unit>米|公尺|m|meter(?:s)?|M)", re.IGNORECASE)
_SEG_ORDER_RE = re.compile(r"第\s*(?P<seg>\d+|[一二两三四五六七八九十]{1,3})\s*段")
_SEG_S_RE = re.compile(r"(?<![A-Za-z0-9])[Ss](?P<seg>\d+)(?![0-9])")
_SEG_SEG_RE = re.compile(r"seg(?:ment)?[\s_\-]?(?P<seg>\d+)", re.IGNORECASE)

_RANGE_RE = re.compile(
    r"(?P<lo>\d+(?:\.\d+)?)\s*(?:到|至|～|~|–|—|-{1,2})\s*"
    r"(?P<hi>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>次\s*[/／每]\s*分(?:钟)?|次每分|spm|strokes?\s*/\s*min|"
    r"秒|秒钟|sec(?:onds?)?|s)?",
    re.IGNORECASE,
)

_GT_WORDS = r"超过了?|大于|高于|多于|不低于|≥|>=|>|above|over|more\s+than|higher\s+than"
_LT_WORDS = (r"低于|小于|少于|不到|不足|不高于|≤|<=|<|below|under|less\s+than|"
             r"lower\s+than|偏低|偏快")
_COMPARE_RE = re.compile(
    r"(?P<dir>" + _GT_WORDS + r"|" + _LT_WORDS + r"|偏慢)\s*"
    r"(?P<num>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>次\s*[/／每]\s*分(?:钟)?|次每分|spm|strokes?\s*/\s*min|"
    r"秒|秒钟|sec(?:onds?)?|s)?",
    re.IGNORECASE,
)

_BARE_RATE_RE = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>次\s*[/／每]\s*分(?:钟)?|次每分|spm)")
_BARE_SEC_RE = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>秒|秒钟|sec(?:onds?)?|s)(?![A-Za-z])", re.IGNORECASE)

_CADENCE_CONTEXT_RE = re.compile(r"划频|频率|cadence|spm|stroke\s*rate|rate", re.IGNORECASE)
_SPLIT_CONTEXT_RE = re.compile(r"分段计时|分段时间|分段|计时|split|seg(?:ment)?\s*time|time", re.IGNORECASE)
_RATE_UNIT_RE = re.compile(r"次\s*[/／每]\s*分|次每分|spm|strokes?\s*/\s*min", re.IGNORECASE)

_TURN_DOMAIN_RE = re.compile(r"转身标记|转身|触壁|turn\s*marker|turn", re.IGNORECASE)
_TURN_NEG_RE = re.compile(
    r"无转身|没有转身|没转身|不带转身|不帶轉身|未转身|转身缺失|不需要转身|不要转身|"
    r"不要\s*带?\s*转身|别\s*带?\s*转身|没有\s*带?\s*转身|不含\s*转身|不包含\s*转身|"
    r"无\s*带?\s*转身|无\s*转身|没有\s*转身|no\s*turn|without\s*turn", re.IGNORECASE)
_TURN_POS_RE = re.compile(
    r"有转身|带转身|含转身|包含转身|需要有?转身|要有?转身|带.*?转身|有.*?转身|"
    r"转身标记[^，。,;；]{0,6}(?:有|存在|true|yes)|with\s*turn|turn\s*present",
    re.IGNORECASE,
)

_ANOMALY_KEYWORDS = re.compile(r"计时异常|计时偏差|计时反常|分段计时异常|划频异常|频率异常|异常片段|异常")

_FILLER_WORDS = [
    "帮我把", "帮我", "查找一下", "查找", "检索", "搜索", "搜一下", "找一下", "找",
    "教练", "训练", "水下", "视频", "片段", "条目", "记录", "数据", "元数据",
    "今天", "相关", "结果", "一下", "疑似", "出现", "哪些", "什么",
    "需要", "要求", "带有", "带", "有", "的", "了", "在", "和", "与", "且", "并",
    "个", "条", "些", "中", "里", "上", "吧", "呢", "吗", "？", "?",
]

_STOP_FRAGMENTS = {
    "", "的", "了", "找", "片段", "视频", "训练", "水下", "教练", "查找", "检索",
    "搜索", "异常", "计时", "划频", "周期", "泳姿", "标记", "分段", "动作", "秒",
    "次", "分", "s", "spm", "true", "false", "yes", "no",
}

_SEPARATOR_RE = re.compile(r"[\s,，。、；;:：!！?？\"'“”‘’（）()\[\]【】{}<>《》~～\-—–·|/\\]+")


def _cycle_value_from_token(token: str) -> Optional[int]:
    token = token.strip()
    if token.isdigit():
        return int(token)
    return cn_number(token)


def extract_cycle_mention(text: str) -> Optional[dict[str, Any]]:
    for regex in _CYCLE_PATTERNS:
        match = regex.search(text)
        if match:
            value = _cycle_value_from_token(match.group("v"))
            if value is not None:
                return {"value": value, "raw_mention": match.group(0), "span": list(match.span())}
    return None


def extract_segment_mentions(text: str) -> list[dict[str, Any]]:
    mentions: list[dict[str, Any]] = []
    seen_spans: list[tuple[int, int]] = []
    for regex, kind in ((_SEG_ORDER_RE, "order"), (_SEG_DISTANCE_UNIT_RE, "distance"),
                        (_SEG_SEG_RE, "seg"), (_SEG_S_RE, "s")):
        for match in regex.finditer(text):
            span = match.span()
            if any(not (span[1] <= s or span[0] >= e) for s, e in seen_spans):
                continue
            raw_mention = match.group(0)
            key = canonical_segment(raw_mention)
            if key:
                mentions.append({"segment": key, "raw_mention": raw_mention, "span": list(span), "kind": kind})
                seen_spans.append(span)
    mentions.sort(key=lambda item: item["span"][0])
    return mentions


def _infer_target(text: str, start: int, end: int, unit: Optional[str]) -> str:
    window = text[max(0, start - 16): min(len(text), end + 6)]
    if unit and _RATE_UNIT_RE.search(unit):
        return "cadence"
    if _CADENCE_CONTEXT_RE.search(window) and not _SPLIT_CONTEXT_RE.search(window):
        return "cadence"
    if _CADENCE_CONTEXT_RE.search(window) and _RATE_UNIT_RE.search(window):
        return "cadence"
    return "split"


def _direction_to_op(direction: str) -> str:
    folded = direction.strip().lower()
    if folded in {"低于", "小于", "少于", "不到", "不足", "不高于", "≤", "<", "below",
                  "under", "less than", "lower than", "偏低", "偏快"}:
        return "lt"
    if folded == "偏慢":
        return "gt"
    return "gt"


def extract_timing_slots(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    slots: list[dict[str, Any]] = []
    claimed: list[tuple[int, int]] = []

    def overlap(span: tuple[int, int]) -> bool:
        return any(not (span[1] <= s or span[0] >= e) for s, e in claimed)

    def nearest_segment(span: tuple[int, int]) -> Optional[str]:
        best = None
        best_dist = None
        for seg in segments:
            s, e = seg["span"]
            dist = abs(s - span[0]) if s <= span[0] else abs(e - span[0])
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best = seg["segment"]
        return best

    # 区间表达优先
    for match in _RANGE_RE.finditer(text):
        span = match.span()
        if overlap(span):
            continue
        lo = float(match.group("lo"))
        hi = float(match.group("hi"))
        if lo > hi:
            lo, hi = hi, lo
        unit = match.group("unit") or ""
        target = _infer_target(text, span[0], span[1], unit)
        claimed.append(span)
        slots.append({
            "target": target,
            "segment": nearest_segment(span) if target == "split" else None,
            "op": "between",
            "threshold": round(lo, 3),
            "threshold2": round(hi, 3),
            "unit": "spm" if target == "cadence" else "s",
            "raw_mention": match.group(0),
            "span": list(span),
        })

    # 比较式阈值
    for match in _COMPARE_RE.finditer(text):
        span = match.span()
        if overlap(span):
            continue
        direction = match.group("dir")
        value = float(match.group("num"))
        unit = match.group("unit") or ""
        target = _infer_target(text, span[0], span[1], unit)
        op = _direction_to_op(direction)
        claimed.append(span)
        slots.append({
            "target": target,
            "segment": nearest_segment(span) if target == "split" else None,
            "op": op,
            "threshold": round(value, 3),
            "threshold2": None,
            "unit": "spm" if target == "cadence" else "s",
            "raw_mention": match.group(0),
            "span": list(span),
            "direction_word": direction,
        })

    # 裸数值 + 单位（无比较词，如“42 次/分”）
    for regex, target_default in ((_BARE_RATE_RE, "cadence"), (_BARE_SEC_RE, "split")):
        for match in regex.finditer(text):
            span = match.span()
            if overlap(span):
                continue
            unit = match.group("unit") or ""
            target = _infer_target(text, span[0], span[1], unit) or target_default
            claimed.append(span)
            slots.append({
                "target": target,
                "segment": nearest_segment(span) if target == "split" else None,
                "op": "near",
                "threshold": round(float(match.group("num")), 3),
                "threshold2": None,
                "unit": "spm" if target == "cadence" else "s",
                "raw_mention": match.group(0),
                "span": list(span),
            })

    # 无阈值的“计时/划频异常”关键词 -> 离群分量
    if _ANOMALY_KEYWORDS.search(text):
        has_split = any(s["target"] == "split" for s in slots)
        has_cad = any(s["target"] == "cadence" for s in slots)
        window_cad = bool(_CADENCE_CONTEXT_RE.search(text))
        if not has_split and not window_cad:
            kw = "计时异常" if "计时异常" in text else "异常"
            idx = text.find(kw)
            slots.append({
                "target": "split", "segment": segments[0]["segment"] if segments else None,
                "op": "anomaly", "threshold": None, "threshold2": None, "unit": "s",
                "raw_mention": kw, "span": [idx, idx + len(kw)] if idx >= 0 else None,
            })
        elif window_cad and not has_cad and not has_split:
            idx = text.find("划频异常")
            slots.append({
                "target": "cadence", "segment": None, "op": "anomaly",
                "threshold": None, "threshold2": None, "unit": "spm",
                "raw_mention": "划频异常", "span": [idx, idx + 4] if idx >= 0 else None,
            })
    slots.sort(key=lambda s: (s["span"][0] if s.get("span") else 0))
    return slots


def extract_stroke_slot(text: str) -> Optional[dict[str, Any]]:
    folded = alias_key(text)
    best: Optional[tuple[int, str, str]] = None  # (alias key length, canonical, alias)
    for canonical, aliases in STROKE_ALIASES.items():
        candidates = [STROKE_ZH[canonical]] + list(aliases)
        for alias in candidates:
            key = alias_key(alias)
            if key and key in folded:
                if best is None or len(key) > best[0]:
                    best = (len(key), canonical, alias)
    if best is None:
        return None
    _, canonical, alias = best
    mention = alias
    match = re.search(re.escape(alias.split()[0]) if " " in alias else re.escape(alias),
                      text, re.IGNORECASE)
    if match and alias.lower() not in text.lower():
        mention = match.group(0)
    elif match:
        mention = match.group(0)
    span = list(match.span()) if match else None
    return {
        "canonical": canonical,
        "zh": STROKE_ZH[canonical],
        "raw_mention": mention,
        "matched_alias": alias,
        "span": span,
    }


def extract_turn_slot(text: str) -> Optional[dict[str, Any]]:
    if not _TURN_DOMAIN_RE.search(text):
        return None
    neg = _TURN_NEG_RE.search(text)
    pos = _TURN_POS_RE.search(text)
    # 否定表达优先（如“不要带转身”）；若否定之后又出现明确肯定短语则取肯定
    if neg and not (pos and pos.start() > neg.start() + len(neg.group(0))):
        wanted = False
        mention = neg.group(0)
        span = list(neg.span())
    else:
        wanted = True
        match = pos or _TURN_DOMAIN_RE.search(text)
        mention = match.group(0)
        span = list(match.span())
    return {"wanted": wanted, "raw_mention": mention, "span": span}


def _absorption_patterns(text: str) -> list[re.Pattern]:
    patterns: list[re.Pattern] = []
    # 泳姿别名（长的优先；短拉丁码加边界）
    aliases: list[str] = []
    for canonical, alias_list in STROKE_ALIASES.items():
        aliases.append(STROKE_ZH[canonical])
        aliases.extend(alias_list)
    for alias in sorted(set(aliases), key=len, reverse=True):
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\s\-]*", alias):
            patterns.append(re.compile(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])",
                                       re.IGNORECASE))
        else:
            patterns.append(re.compile(re.escape(alias), re.IGNORECASE))
    patterns.extend(_CYCLE_PATTERNS)
    patterns.extend([_SEG_ORDER_RE, _SEG_DISTANCE_UNIT_RE, _SEG_SEG_RE, _SEG_S_RE])
    patterns.extend([_RANGE_RE, _COMPARE_RE, _BARE_RATE_RE, _BARE_SEC_RE])
    patterns.append(_TURN_DOMAIN_RE)
    patterns.append(_ANOMALY_KEYWORDS)
    # 字段领域词在结构槽位正则之后吸收，避免先吃掉“周期/计时”等关键词
    # 导致“第3周期”这类完整短语被拆散成残余。
    domain_words = [
        "分段计时区间", "分段计时", "分段时间", "划频次数", "划频", "频率", "动作周期",
        "转身标记", "转身", "触壁", "泳姿标签", "泳姿", "周期", "区间", "之间",
        "split time", "split times", "split", "cadence", "stroke rate", "turn marker",
        "计时", "标记", "异常",
    ]
    for word in sorted(set(domain_words), key=len, reverse=True):
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\s\-]*", word):
            patterns.append(re.compile(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])",
                                       re.IGNORECASE))
        else:
            patterns.append(re.compile(re.escape(word)))
    for word in sorted(set(_FILLER_WORDS), key=len, reverse=True):
        patterns.append(re.compile(re.escape(word)))
    return patterns


def compute_residual(text: str) -> list[str]:
    remaining = text
    for pattern in _absorption_patterns(text):
        remaining = pattern.sub(" ", remaining)
    fragments: list[str] = []
    for fragment in _SEPARATOR_RE.split(remaining):
        fragment = norm_text(fragment).strip(" 的了和与且")
        if not fragment:
            continue
        if fragment.lower() in _STOP_FRAGMENTS:
            continue
        if re.fullmatch(r"[\d\.\s]+", fragment):
            continue
        fragments.append(fragment)
    # 去重保序
    seen: set[str] = set()
    result: list[str] = []
    for fragment in fragments:
        key = alias_key(fragment)
        if key not in seen:
            seen.add(key)
            result.append(fragment)
    return result


def parse_query_text(text: Any, query_id: Optional[str] = None) -> dict[str, Any]:
    raw_text = text if isinstance(text, str) else ("" if text is None else str(text))
    base = {"query_id": query_id, "raw_text": raw_text}
    if not raw_text.strip():
        residual: list[str] = []
        return {
            **base, "status": "E_QUERY", "slots": {"stroke": None, "cycle": None,
                                                    "timing": [], "turn": None},
            "residual": residual,
            "error": {"code": "E_QUERY", "message": "检索描述为空", "raw_text": raw_text},
        }

    stroke_slot = extract_stroke_slot(raw_text)
    cycle_slot = extract_cycle_mention(raw_text)
    segments = extract_segment_mentions(raw_text)
    timing_slots = extract_timing_slots(raw_text, segments)
    turn_slot = extract_turn_slot(raw_text)
    residual = compute_residual(raw_text)

    executable = bool(stroke_slot or cycle_slot or timing_slots or turn_slot)
    slots = {
        "stroke": stroke_slot,
        "cycle": cycle_slot,
        "timing": timing_slots,
        "turn": turn_slot,
        "segment_mentions": segments,
    }
    if not executable:
        return {
            **base, "status": "E_QUERY", "slots": slots, "residual": residual,
            "error": {"code": "E_QUERY",
                      "message": "描述未包含泳姿/周期/计时/转身任一可执行条件",
                      "raw_text": raw_text, "residual": residual},
        }
    return {**base, "status": "ok", "slots": slots, "residual": residual}


def slot_channels(parsed: dict[str, Any]) -> dict[str, bool]:
    """把解析槽位映射到四个分量字段的查询侧有效性。"""
    slots = parsed.get("slots", {})
    timing = slots.get("timing", []) or []
    channels = {
        "stroke": bool(slots.get("stroke")),
        "cycle": bool(slots.get("cycle")),
        "split": any(t.get("target") == "split" for t in timing),
        "cadence_turn": any(t.get("target") == "cadence" for t in timing) or bool(slots.get("turn")),
    }
    return channels


def primary_conditions(parsed: dict[str, Any]) -> dict[str, Any]:
    """提取评分所需的主条件（每个通道取第一个相关槽位）。"""
    slots = parsed.get("slots", {})
    timing = slots.get("timing", []) or []
    split_cond = next((t for t in timing if t.get("target") == "split"), None)
    cadence_cond = next((t for t in timing if t.get("target") == "cadence"), None)
    return {
        "stroke": slots.get("stroke"),
        "cycle": slots.get("cycle"),
        "split": split_cond,
        "cadence": cadence_cond,
        "turn": slots.get("turn"),
    }


def parse_queries_document(queries_doc: dict[str, Any]) -> list[dict[str, Any]]:
    results = []
    for entry in queries_doc.get("queries", []):
        parsed = parse_query_text(entry.get("raw_text", ""), query_id=entry.get("query_id"))
        parsed["kind"] = entry.get("kind", "labeled")
        parsed["has_labels"] = bool(entry.get("labels"))
        results.append(parsed)
    return results
