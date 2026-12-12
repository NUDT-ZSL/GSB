from __future__ import annotations

import re
import unicodedata


_CN_DIGITS = {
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
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_NUM_CHARS = "".join(_CN_DIGITS) + "".join(_CN_UNITS)


def nfkc(value: object) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFKC", str(value)).strip()


def normalize_key(value: object) -> str:
    """字段名／称谓归一：忽略大小写、空白、下划线与常见标点。"""
    text = nfkc(value).lower()
    return re.sub(r"[\s_\-—－:：/\\|,.，。()（）\[\]【】'\"“”‘’]+", "", text)


def clean_space(value: object) -> str:
    return re.sub(r"\s+", " ", nfkc(value)).strip()


def chinese_to_int(text: str) -> int | None:
    """把 0 至 9999 的常见中文数字转换为整数。"""
    text = nfkc(text)
    if not text:
        return None
    if text.isdigit():
        try:
            return int(text)
        except ValueError:
            return None
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    if not any(ch in _CN_UNITS for ch in text):
        # 例如“三四”不作为数词猜测。
        if all(ch in _CN_DIGITS for ch in text):
            value = 0
            for ch in text:
                value = value * 10 + _CN_DIGITS[ch]
            return value
        return None
    total = 0
    current = 0
    for ch in text:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if unit == 10000:
                total = (total + current) * unit
            else:
                if current == 0:
                    current = 1
                total += current * unit
            current = 0
        else:
            return None
    return total + current


def number_to_int(text: str) -> int | None:
    text = nfkc(text).replace(",", "")
    m = re.fullmatch(r"(\d+)(?:\.0+)?", text)
    if m:
        return int(m.group(1))
    return chinese_to_int(text)


def int_to_cn(value: int) -> str:
    """用于生成常见艇位／时间称谓。"""
    if value < 0 or value > 99:
        return str(value)
    if value < 10:
        return "零一二三四五六七八九"[value]
    if value == 10:
        return "十"
    if value < 20:
        return "十" + "零一二三四五六七八九"[value - 10]
    tens, ones = divmod(value, 10)
    head = "零一二三四五六七八九"[tens] + "十"
    return head if ones == 0 else head + "零一二三四五六七八九"[ones]


def normalize_digits(value: str) -> str:
    """将中文/全角数字统一为阿拉伯数字，保留其他字符。"""
    text = nfkc(value)

    def repl(match: re.Match[str]) -> str:
        num = chinese_to_int(match.group(0))
        return str(num) if num is not None else match.group(0)

    return re.sub(f"[{_CN_NUM_CHARS}]+", repl, text)


def date_key(value: object) -> str:
    text = nfkc(value)
    if not text:
        return "UNKNOWN"
    m = re.search(r"(?P<y>\d{4})[年/-](?P<m>\d{1,2})[月/-](?P<d>\d{1,2})", text)
    if m:
        return f"{int(m.group('y')):04d}-{int(m.group('m')):02d}-{int(m.group('d')):02d}"
    m = re.match(r"(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})", text)
    if m:
        return f"{m.group('y')}-{m.group('m')}-{m.group('d')}"
    return text[:10]


def normalize_mode(value: object) -> str:
    raw = normalize_key(value)
    if any(x in raw for x in ("oral", "spoken", "voice", "asr", "transcri", "口述", "转写", "录音", "语音")):
        return "oral"
    if any(x in raw for x in ("hand", "manual", "written", "note", "手写", "补录", "笔录", "手记")):
        return "handwritten"
    return raw or "unknown"


def ordinal_key(text: str) -> int | None:
    """解析“第四、4、四号、第4组”中的序号。"""
    text = nfkc(text)
    m = re.search(r"第?\s*([0-9]+|[" + _CN_NUM_CHARS + r"]+)", text)
    if not m:
        return None
    return number_to_int(m.group(1))

