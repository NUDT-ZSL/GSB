from __future__ import annotations

import calendar
import re
import unicodedata
from typing import Any


_CHINESE_DIGITS = {
    "零": 0,
    "〇": 0,
    "○": 0,
    "一": 1,
    "壹": 1,
    "二": 2,
    "贰": 2,
    "两": 2,
    "三": 3,
    "叁": 3,
    "四": 4,
    "肆": 4,
    "五": 5,
    "伍": 5,
    "六": 6,
    "陆": 6,
    "七": 7,
    "柒": 7,
    "八": 8,
    "捌": 8,
    "九": 9,
    "玖": 9,
}
_CHINESE_UNITS = {
    "十": 10,
    "拾": 10,
    "百": 100,
    "佰": 100,
    "千": 1000,
    "仟": 1000,
}


def normalize_text(text: str) -> str:
    text = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    # 使用 NFC 而不使用 NFKC，避免把中文全角标点转换成半角，
    # 否则输出的人工核对引文将不再与合同原文一致。
    return unicodedata.normalize("NFC", text)


def chinese_number(value: str) -> int | None:
    """将常见中文整数转换为阿拉伯数字。

    除普通整数外，也支持“二〇二三”这类逐位数字写法。
    """

    value = re.sub(r"\s+", "", value)
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if all(ch in _CHINESE_DIGITS for ch in value):
        return int("".join(str(_CHINESE_DIGITS[ch]) for ch in value))

    total = 0
    section = 0
    number = 0
    found = False
    for char in value:
        if char in _CHINESE_DIGITS:
            number = _CHINESE_DIGITS[char]
            found = True
        elif char in _CHINESE_UNITS:
            unit = _CHINESE_UNITS[char]
            if number == 0:
                number = 1
            section += number * unit
            number = 0
            found = True
        elif char == "万":
            section += number
            total += section * 10000
            section = 0
            number = 0
            found = True
        else:
            return None
    if not found:
        return None
    return total + section + number


def clause_number(value: str) -> int | None:
    value = re.sub(r"\s+", "", value)
    if value.isdigit():
        return int(value)
    return chinese_number(value)


def normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    value = normalize_text(value).strip()

    numeric = re.search(
        r"(?P<year>\d{4})\s*(?:年|[-/.])\s*(?P<month>\d{1,2})\s*(?:月|[-/.])\s*(?P<day>\d{1,2})\s*日?",
        value,
    )
    if numeric:
        year, month, day = (
            int(numeric.group("year")),
            int(numeric.group("month")),
            int(numeric.group("day")),
        )
    else:
        chinese = re.search(
            r"(?P<year>[零〇○一二三四五六七八九]{4})\s*年"
            r"(?P<month>[零〇○一二三四五六七八九十拾两]+)\s*月"
            r"(?P<day>[零〇○一二三四五六七八九十拾两]+)\s*日",
            value,
        )
        if not chinese:
            return None
        year = chinese_number(chinese.group("year"))
        month = chinese_number(chinese.group("month"))
        day = chinese_number(chinese.group("day"))
        if year is None or month is None or day is None:
            return None

    try:
        if year < 1900 or year > 2200:
            return None
        if month < 1 or month > 12:
            return None
        max_day = calendar.monthrange(year, month)[1]
        if day < 1 or day > max_day:
            return None
    except (ValueError, calendar.IllegalMonthError):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def normalize_version(value: str | None) -> tuple[str | None, list[int], str | None]:
    if not value:
        return None, [], "版本号缺失"
    value = normalize_text(value).strip()
    match = re.search(r"(?:v(?:ersion)?\s*)?(\d+(?:[._-]\d+)*)", value, re.IGNORECASE)
    if match:
        label = re.sub(r"[_-]", ".", match.group(1))
        parts = [int(part) for part in label.split(".")]
        return label, parts, None
    chinese = re.search(r"第\s*([零〇○一二三四五六七八九十百两]+)\s*版", value)
    if chinese:
        number = chinese_number(chinese.group(1))
        if number is not None:
            return str(number), [number], None
    return value, [], "无法将版本号规范化为数字序号"


def parse_as_of(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = normalize_date(value)
    if normalized is None:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
            return value.strip()
        raise ValueError(f"无法解析查询时点日期: {value}")
    return normalized


def sentence_split(text: str) -> list[str]:
    sentences = re.split(r"(?<=[。！？!?；;])|\n+", text)
    result: list[str] = []
    for sentence in sentences:
        cleaned = sentence.strip()
        if cleaned:
            result.append(cleaned)
    return result


def split_sentences_with_offsets(text: str) -> list[tuple[str, int]]:
    result: list[tuple[str, int]] = []
    for match in re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]?", text):
        raw = match.group(0)
        stripped = raw.strip()
        if stripped:
            offset = match.start() + raw.find(stripped)
            result.append((stripped, offset))
    return result


def slugify(value: str, fallback: str = "document") -> str:
    value = normalize_text(value).strip().lower()
    value = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", value, flags=re.UNICODE)
    value = re.sub(r"-{2,}", "-", value).strip("-._")
    return value or fallback


def percent_value(text: str) -> tuple[float | None, str | None]:
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if match:
        return float(match.group(1)), match.group(0)
    chinese = re.search(r"百分之\s*([零〇○一二三四五六七八九十百两]+)", text)
    if chinese:
        number = chinese_number(chinese.group(1))
        if number is not None:
            return float(number), chinese.group(0)
    return None, None


def to_number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    cleaned = value.replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None
