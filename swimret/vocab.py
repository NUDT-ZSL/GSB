"""统一归一词典与文本/区间解析原语。

所有归一函数都是纯函数，生成器、装载器、查询解析器与独立验收脚本
各自内嵌等价规则；本模块是项目内的权威实现。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

# ---------------------------------------------------------------------------
# 泳姿：规范名 -> 中文展示名 / 同义写法
# ---------------------------------------------------------------------------

STROKE_CANONICAL = [
    "freestyle",
    "breaststroke",
    "backstroke",
    "butterfly",
    "medley",
]

STROKE_ZH = {
    "freestyle": "自由泳",
    "breaststroke": "蛙泳",
    "backstroke": "仰泳",
    "butterfly": "蝶泳",
    "medley": "混合泳",
}

STROKE_ALIASES: dict[str, list[str]] = {
    "freestyle": [
        "自由泳", "自由式", "自由", "爬泳", "捷泳",
        "freestyle", "free style", "free-style", "free",
        "front crawl", "frontcrawl", "crawl", "FR", "F",
    ],
    "breaststroke": [
        "蛙泳", "蛙式", "蛙", " breast stroke", "breast-stroke",
        "breaststroke", "breast", "BR", "B",
    ],
    "backstroke": [
        "仰泳", "仰式", "仰", "背泳", "back stroke", "back-stroke",
        "backstroke", "back", "BK", "BA",
    ],
    "butterfly": [
        "蝶泳", "蝶式", "蝶", "蝴蝶泳", "海豚泳", "butterfly stroke",
        "butterfly-stroke", "butterfly", "fly", "BF", "FL",
    ],
    "medley": [
        "混合泳", "混合式", "混合", "个人混合泳", "medley",
        "individual medley", "IM", "M",
    ],
}

# 显式无法识别的泳姿样例（错误夹具 / 边界测试使用）
UNKNOWN_STROKE_SAMPLES = ["狗刨", "dog paddle", "水上漂"]


def norm_text(value: object) -> str:
    """NFKC 归一、去首尾空白并折叠内部空白。"""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text


def alias_key(value: object) -> str:
    """生成别名匹配键：NFKC + casefold + 去除空白与常见标点。"""
    text = unicodedata.normalize("NFKC", str(value if value is not None else ""))
    text = text.casefold()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[\-_/.,()（）\[\]【】、:：;；'\"“”‘’]", "", text)
    return text


_STROKE_LOOKUP: dict[str, str] = {}
for _canonical, _aliases in STROKE_ALIASES.items():
    _STROKE_LOOKUP[alias_key(STROKE_ZH[_canonical])] = _canonical
    for _alias in _aliases:
        _STROKE_LOOKUP[alias_key(_alias)] = _canonical


def normalize_stroke(raw: object) -> Optional[str]:
    """把任意泳姿写法映射到规范名；无法识别返回 None。"""
    key = alias_key(raw)
    if not key:
        return None
    return _STROKE_LOOKUP.get(key)


def stroke_display(canonical: Optional[str]) -> str:
    if canonical is None:
        return ""
    return STROKE_ZH.get(canonical, canonical)


# ---------------------------------------------------------------------------
# 中文数字 / 周期编号
# ---------------------------------------------------------------------------

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def cn_number(text: str) -> Optional[int]:
    """解析简单中文整数（1..99），失败返回 None。"""
    text = text.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS[left] if left else 1
        ones = _CN_DIGITS[right] if right else 0
        return tens * 10 + ones
    return None


_CYCLE_DIGIT_RE = re.compile(r"(\d{1,4})")
_CYCLE_CN_RE = re.compile(r"第\s*([一二两三四五六七八九十〇零]{1,3})\s*个?\s*(?:动作)?周期")
_CYCLE_CN_BARE_RE = re.compile(r"周期\s*([一二两三四五六七八九十]{1,3})")


def parse_cycle(raw: object) -> Optional[int]:
    """解析动作周期编号：整数、3、'第3周期'、'第三周期'、'cycle-5'、'C07' 等。"""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        number = float(raw)
        if number < 0 or number != int(number):
            return None
        return int(number)
    text = norm_text(raw)
    if not text:
        return None
    match = _CYCLE_CN_RE.search(text)
    if match:
        value = cn_number(match.group(1))
        if value is not None:
            return value
    match = _CYCLE_CN_BARE_RE.search(text)
    if match:
        value = cn_number(match.group(1))
        if value is not None:
            return value
    match = _CYCLE_DIGIT_RE.search(text)
    if match:
        return int(match.group(1))
    value = cn_number(text)
    return value


# ---------------------------------------------------------------------------
# 分段区间（50米 / 50m / 第一段 / S1 ...）
# ---------------------------------------------------------------------------

_SEG_DISTANCE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:米|公尺|m|meters?|metres?)?", re.IGNORECASE)
_SEG_S_RE = re.compile(r"(?:^|[\s_\-])s\s*(\d+)\b", re.IGNORECASE)
_SEG_CN_ORDER_RE = re.compile(r"第\s*([0-9]+|[一二两三四五六七八九十]{1,3})\s*段")
_SEG_SEG_RE = re.compile(r"seg(?:ment)?[\s_\-]*([0-9]+)", re.IGNORECASE)


def canonical_segment(raw: object) -> str:
    """把分段区间写法归一为稳定键，如 '50m'、'S1'；无法识别则返回归一原文。"""
    if raw is None:
        return ""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        number = float(raw)
        if number == int(number):
            return f"{int(number)}m"
        return f"{number:g}m"
    text = norm_text(raw)
    if not text:
        return ""
    compact = text.replace(" ", "").lower()
    match = _SEG_CN_ORDER_RE.search(text)
    if match:
        inner = match.group(1)
        value = int(inner) if inner.isdigit() else cn_number(inner)
        if value is not None:
            return f"S{value}"
    match = _SEG_S_RE.search(" " + text + " ")
    if match:
        return f"S{int(match.group(1))}"
    match = _SEG_SEG_RE.search(compact)
    if match:
        return f"S{int(match.group(1))}"
    match = _SEG_DISTANCE_RE.search(compact)
    if match:
        number = float(match.group(1))
        has_unit = bool(re.search(r"(?:米|公尺|m|meter)", compact))
        if has_unit or number in (25, 50, 100, 150, 200, 400):
            if number == int(number):
                return f"{int(number)}m"
            return f"{number:g}m"
    return compact


def extract_segment_mention(text: str) -> Optional[tuple[str, str, tuple[int, int]]]:
    """从查询文本中抽取第一个分段区间表达，返回 (规范键, 原文, 跨度)。"""
    if not text:
        return None
    for regex, kind in (
        (_SEG_CN_ORDER_RE, "order"),
        (_SEG_DISTANCE_RE, "distance"),
        (_SEG_SEG_RE, "seg"),
    ):
        match = regex.search(text)
        if match:
            raw_mention = match.group(0)
            key = canonical_segment(raw_mention)
            if key:
                return key, raw_mention, match.span()
    match = _SEG_S_RE.search(" " + text + " ")
    if match:
        mention = match.group(0).strip()
        key = canonical_segment(mention)
        # 跨度在补空格后的字符串中，近似映射回原文（S 开头的简单情形）
        start = text.lower().find(mention.lower())
        return key, mention, (max(start, 0), max(start, 0) + len(mention))
    return None


# ---------------------------------------------------------------------------
# 秒 / 划频数值
# ---------------------------------------------------------------------------

_SECONDS_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*(?:m(?::|：)(\d{1,2}(?:\.\d+)?))?"
    r"\s*(?:秒|秒钟|s|sec(?:onds?)?)?",
    re.IGNORECASE,
)


def parse_seconds(raw: object) -> Optional[float]:
    """解析分段计时为秒；支持 28.4、'28.4s'、'1分02.3秒'、'1:02.3'。"""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = norm_text(raw)
    if not text or alias_key(text) in {"", "na", "n/a", "null", "none", "缺失", "未知", "缺测"}:
        return None
    minute_colon = re.match(r"^(-?\d+)\s*[:：]\s*(\d{1,2}(?:\.\d+)?)$", text)
    if minute_colon:
        minutes = int(minute_colon.group(1))
        seconds = float(minute_colon.group(2))
        return minutes * 60 + seconds
    minute_cn = re.search(r"(\d+(?:\.\d+)?)\s*分(?:钟)?", text)
    second_cn = re.search(r"(\d+(?:\.\d+)?)\s*秒", text)
    if minute_cn or second_cn:
        total = 0.0
        if minute_cn:
            total += float(minute_cn.group(1)) * 60
        if second_cn:
            total += float(second_cn.group(1))
        elif minute_cn:
            total += 0.0
        else:
            return None
        return total
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if match:
        return float(match.group(0))
    return None


_RATE_UNIT_RE = re.compile(r"(次\s*[/／每]\s*分(?:钟)?|次每分|spm|strokes?\s*/\s*min|rpm)", re.IGNORECASE)
_RATE_NUMBER_RE = re.compile(r"(-?\d+(?:\.\d+)?)")


def parse_rate(raw: object) -> Optional[float]:
    """解析划频（次/分）数值。"""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = norm_text(raw)
    if not text or alias_key(text) in {"na", "n/a", "null", "none", "缺失", "未知", "缺测", ""}:
        return None
    match = _RATE_NUMBER_RE.search(text)
    if match:
        return float(match.group(1))
    return None


# ---------------------------------------------------------------------------
# 转身标记
# ---------------------------------------------------------------------------

TURN_PRESENT_TOKENS = {
    "true", "1", "yes", "y", "t", "有", "带", "是", "存在",
    "有转身", "带转身", "含转身", "转身", "触壁", "turn", "turnpresent",
    "hasturn", "has_turn", "turn_present", "turnmarker", "turn_marked",
}

TURN_ABSENT_TOKENS = {
    "false", "0", "no", "n", "f", "无", "不带", "否", "不存在",
    "无转身", "没有转身", "未转身", "转身缺失", "noturn", "no_turn",
    "turnabsent", "turn_missing",
}

TURN_MISSING_TOKENS = {
    "null", "none", "na", "n/a", "?", "？", "", "缺失", "缺测", "未知",
    "missing", "unknown", "未记录", "无记录",
}


def parse_turn_marker(raw: object) -> tuple[Optional[bool], str]:
    """返回 (True=有转身 / False=无转身 / None=缺失, 归一规则说明)。"""
    if raw is None:
        return None, "missing:value_none"
    if isinstance(raw, bool):
        return raw, f"bool:{raw}"
    if isinstance(raw, (int, float)):
        if raw == 1:
            return True, "numeric:1->true"
        if raw == 0:
            return False, "numeric:0->false"
        return None, f"missing:unrecognized_numeric:{raw}"
    key = alias_key(raw)
    if key in TURN_MISSING_TOKENS or norm_text(raw) in {"", "-", "—"}:
        return None, f"missing:marker:{norm_text(raw)!r}"
    if key in {alias_key(t) for t in TURN_PRESENT_TOKENS}:
        return True, f"alias:{norm_text(raw)!r}->true"
    if key in {alias_key(t) for t in TURN_ABSENT_TOKENS}:
        return False, f"alias:{norm_text(raw)!r}->false"
    return None, f"missing:unrecognized_turn_token:{norm_text(raw)!r}"


# ---------------------------------------------------------------------------
# 字段来源键名（同一字段在原始元数据中可能使用不同键）
# ---------------------------------------------------------------------------

FIELD_SOURCE_KEYS: dict[str, list[str]] = {
    "stroke": ["stroke_label", "stroke", "swim_style", "style", "stroke_type", "泳姿", "泳姿标签"],
    "cycle": ["cycle_no", "cycle", "cycle_index", "action_cycle", "cycle_id", "周期", "动作周期编号"],
    "split": ["split_times", "splits", "split", "seg_times", "segment_times", "分段计时", "分段时间"],
    "cadence": ["stroke_rate", "cadence", "cadence_spm", "rate_spm", "stroke_frequency", "stroke_freq", "划频", "划频次数"],
    "turn": ["turn_flag", "turn", "turn_marker", "has_turn", "turn_present", "转身标记", "转身", "是否转身"],
}

MISSING_MARKER_KEYS = ["missing_fields", "missing_markers", "missing", "缺失字段", "缺失标记"]


def find_source_key(record: dict, field: str) -> Optional[str]:
    """在原始记录中找到该字段实际使用的键（先精确后小写匹配）。"""
    for key in FIELD_SOURCE_KEYS[field]:
        if key in record:
            return key
    lowered = {str(k).strip().lower(): k for k in record.keys()}
    for key in FIELD_SOURCE_KEYS[field]:
        actual = lowered.get(key.strip().lower())
        if actual is not None:
            return actual
    return None
