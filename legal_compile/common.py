"""共享工具：中文数字、日期归一化、文本切分、标识构造。"""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional

CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def cn_to_int(text: str) -> Optional[int]:
    """把 ``8``、``八``、``十二``、``第二百三十四条`` 中的数字部分转成 int。"""
    if text is None:
        return None
    text = text.strip()
    if text.isdigit():
        return int(text)
    total = 0
    pending = 0
    saw_unit = False
    for ch in text:
        if ch in CN_DIGITS:
            pending = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            saw_unit = True
            unit = CN_UNITS[ch]
            if pending == 0:
                pending = 1
            total += pending * unit
            pending = 0
        else:
            return None
    total += pending
    return total if (saw_unit or total > 0) else None


def int_to_cn(n: int) -> str:
    """小整数转中文数字（生成器文案用）。"""
    if n < 10:
        return "零一二三四五六七八九"[n]
    if n < 20:
        return "十" + ("零一二三四五六七八九"[n - 10] if n > 10 else "")
    if n < 100:
        tens, ones = divmod(n, 10)
        return "零一二三四五六七八九"[tens] + "十" + (
            "零一二三四五六七八九"[ones] if ones else ""
        )
    raise ValueError("int_to_cn only supports <100")


_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?")


def iso_date(year: int, month: int, day: Optional[int]) -> str:
    if day is None:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"


def find_dates(text: str) -> List[Dict]:
    """返回文本中所有绝对日期表达式及其偏移与 ISO 归一化值。"""
    out: List[Dict] = []
    for m in _DATE_RE.finditer(text):
        year, month = int(m.group(1)), int(m.group(2))
        day = int(m.group(3)) if m.group(3) else None
        try:
            if day is not None:
                date(year, month, day)
        except ValueError:
            continue
        out.append({
            "raw": m.group(0),
            "start": m.start(),
            "end": m.end(),
            "iso": iso_date(year, month, day),
            "precision": "day" if day is not None else "month",
        })
    return out


def add_days(iso: str, days: int) -> str:
    if len(iso) == 7:  # YYYY-MM，按月精度锚点按当月 1 日计
        y, m = map(int, iso.split("-"))
        base = date(y, m, 1)
    else:
        y, m, d = map(int, iso.split("-"))
        base = date(y, m, d)
    from datetime import timedelta

    return (base + timedelta(days=days)).isoformat()


def add_months(iso: str, months: int) -> str:
    y, m = map(int, iso[:7].split("-"))
    m += months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    if len(iso) == 7:
        return f"{y:04d}-{m:02d}"
    d = int(iso[8:10])
    import calendar

    d = min(d, calendar.monthrange(y, m)[1])
    return f"{y:04d}-{m:02d}-{d:02d}"


_REL_DAY_PATTERNS = [
    (re.compile(r"次日|第二天|翌日|次日凌晨"), ("day", 1)),
    (re.compile(r"当日|当天|同日|当场|当时|即日"), ("day", 0)),
    (re.compile(r"第?\s*([0-9]+|[一二两三四五六七八九十]+)\s*日"), ("day_n", None)),
    (re.compile(r"([0-9]+|[一二两三四五六七八九十]+)\s*天"), ("day_n", None)),
    (re.compile(r"一周后|一个星期后|7\s*天后?"), ("day", 7)),
    (re.compile(r"([0-9]+|[一二两三四五六七八九十]+)\s*个月后?|一个月后|一月后"), ("month_n", None)),
]


def relative_delta(expr: str) -> Optional[Dict]:
    """识别相对时间表达式的位移类型与数量。"""
    for pat, kind in _REL_DAY_PATTERNS:
        m = pat.search(expr)
        if not m:
            continue
        if kind[0] == "day":
            return {"unit": "day", "delta": kind[1]}
        if kind[0] == "month":
            num = 1 if m.group(1) is None else cn_to_int(m.group(1))
            return {"unit": "month", "delta": num or 1}
        raw_num = m.group(1)
        num = cn_to_int(raw_num)
        if num is None:
            continue
        return {"unit": "day", "delta": num}
    return None


def resolve_relative(expr: str, anchor_iso: str) -> Optional[str]:
    delta = relative_delta(expr)
    if delta is None:
        return None
    if delta["unit"] == "month":
        return add_months(anchor_iso, delta["delta"])
    return add_days(anchor_iso, delta["delta"])


def article_key(
    law_id: Optional[str],
    article_no: Optional[int],
    paragraph_no: Optional[int] = None,
    range_end: Optional[int] = None,
) -> str:
    """规范化条文标识：``HTF#A8#P2`` / ``HTF#A8-A12`` / ``UNKNOWN::《x》#A2``。"""
    base = law_id or "UNKNOWN"
    if article_no is None:
        return base
    key = f"{base}#A{article_no}"
    if range_end is not None and range_end != article_no:
        key += f"-A{range_end}"
    if paragraph_no is not None:
        key += f"#P{paragraph_no}"
    return key


def strip_book_title(name: str) -> str:
    """去掉书名号与空白，返回法规名称本体。"""
    return re.sub(r"[《》\s\"“”‘’（）()]+", "", name or "")


_SENT_SPLIT_RE = re.compile(r"[^。！？!?\n]*[。！？!?]?")


def split_sentences(text: str) -> List[Dict]:
    """按句末标点（。！？）切句；分号/逗号在 split_clauses 中作句法块边界。"""
    sentences: List[Dict] = []
    pos = 0
    for m in re.finditer(r"[^。！？!?\n]+[。！？!?]?", text):
        seg = m.group(0)
        if not seg.strip():
            continue
        start = m.start()
        end = m.end()
        sentences.append({"index": len(sentences), "start": start, "end": end, "text": seg})
        pos = end
    if pos < len(text) and text[pos:].strip():
        sentences.append({"index": len(sentences), "start": pos, "end": len(text), "text": text[pos:]})
    return sentences


_CLAUSE_SPLIT_RE = re.compile(r"[^，,、；;]+[，,、；;]?")


def split_clauses(text: str, base: int = 0) -> List[Dict]:
    """按逗号/顿号/分号切块，偏移基于整段文本（base 为该句在段落中的起点）。"""
    clauses: List[Dict] = []
    for m in _CLAUSE_SPLIT_RE.finditer(text):
        seg = m.group(0)
        if not seg.strip():
            continue
        clauses.append({
            "start": base + m.start(),
            "end": base + m.end(),
            "text": seg,
        })
    return clauses


def containing_span(spans: List[Dict], pos: int) -> Optional[Dict]:
    """返回包含偏移 pos 的切分块（spans 含 start/end）。"""
    for sp in spans:
        if sp["start"] <= pos < sp["end"]:
            return sp
    for sp in spans:
        if sp["start"] <= pos <= sp["end"]:
            return sp
    return None


def snippet_around(text: str, start: int, end: int, radius: int = 40) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    return text[lo:hi].replace("\n", " ")
