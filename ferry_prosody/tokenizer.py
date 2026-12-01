from __future__ import annotations

import re
from dataclasses import dataclass, field

from .dictionary import PhonemeDictionary
from .errors import ErrorCode, Severity, diagnostic
from .models import Diagnostic, Syllable, Token


BUILTIN_WORDS: dict[str, str] = {
    "渡轮码头": "N",
    "渡轮": "N",
    "码头": "N",
    "广播": "N",
    "广播稿": "N",
    "航班": "N",
    "航班号": "N",
    "航次": "N",
    "潮位": "N",
    "泊位": "N",
    "登船口": "N",
    "登船": "V",
    "码头前沿": "N",
    "旅客": "N",
    "乘客": "N",
    "行李": "N",
    "儿童": "N",
    "随行": "A",
    "安全": "A",
    "信息": "N",
    "时间": "NT",
    "窗口": "N",
    "语音": "N",
    "合成": "V",
    "预警": "N",
    "警戒线": "N",
    "当前": "NT",
    "目前": "NT",
    "现在": "NT",
    "今天": "NT",
    "明天": "NT",
    "上午": "NT",
    "下午": "NT",
    "晚上": "NT",
    "原定": "V",
    "预计": "V",
    "延误": "V",
    "变更": "N",
    "取消": "V",
    "暂停": "V",
    "停止": "V",
    "靠泊": "V",
    "前往": "V",
    "留意": "V",
    "注意": "V",
    "携带": "V",
    "照看": "V",
    "感谢": "V",
    "配合": "V",
    "通知": "V",
    "发布": "V",
    "上涨": "V",
    "下降": "V",
    "调整": "V",
    "影响": "N",
    "超过": "V",
    "改由": "P",
    "改为": "V",
    "由于": "P",
    "因为": "P",
    "所以": "C",
    "但是": "C",
    "同时": "C",
    "另外": "C",
    "以及": "C",
    "快速": "A",
    "及时": "A",
    "亲爱": "A",
    "不便": "A",
    "需要": "V",
    "请勿": "V",
    "禁止": "V",
    "关闭": "V",
    "由": "P",
    "因": "P",
    "受": "P",
    "在": "P",
    "从": "P",
    "至": "P",
    "为": "P",
    "向": "P",
    "将": "D",
    "已经": "D",
    "已": "D",
    "正在": "D",
    "请": "V",
    "我们": "R",
    "您": "R",
    "并": "C",
    "但": "C",
    "及": "C",
    "或": "C",
    "和": "C",
    "与": "C",
    "的": "DEG",
    "地": "DEG",
    "得": "DEG",
    "了": "AS",
    "着": "AS",
    "过": "AS",
    "号": "M",
    "点": "M",
    "分": "M",
    "时": "M",
    "次": "M",
    "班": "M",
    "层": "M",
}

NUMBER_CHARS = "零〇一二两三四五六七八九十百千万亿"
DIGIT_MAP = {
    "0": "零",
    "1": "一",
    "2": "二",
    "3": "三",
    "4": "四",
    "5": "五",
    "6": "六",
    "7": "七",
    "8": "八",
    "9": "九",
}
CHINESE_DIGITS = "零一二三四五六七八九"

PUNCTUATION = set(
    "，,。.！!？?；;：:、（）()【】[]《》〈〉“”‘’\"'…—·~～"
)
SENTENCE_END = set("。！？!?；;")
SOFT_BREAK_PUNCTUATION = set("，,、")

TIME_RE = re.compile(r"(?<!\d)(\d{1,2})[:：](\d{2})(?!\d)")
FLIGHT_RE = re.compile(r"[A-Za-z]{1,4}[-]?\d{2,5}")
ARABIC_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
CHINESE_NUMBER_WITH_CLASSIFIER_RE = re.compile(
    rf"[{NUMBER_CHARS}]+(?:号|点|分|时|人|次|班|层|口|米|厘米|分钟|小时)"
)
CHINESE_NUMBER_RE = re.compile(rf"[{NUMBER_CHARS}]+")
LATIN_WORD_RE = re.compile(r"[A-Za-z]+")


@dataclass(slots=True)
class SentenceSlice:
    text: str
    start_char: int
    end_char: int


@dataclass(slots=True)
class TokenizeResult:
    tokens: list[Token]
    diagnostics: list[Diagnostic] = field(default_factory=list)


def is_cjk(char: str) -> bool:
    codepoint = ord(char)
    return (
        0x3400 <= codepoint <= 0x4DBF
        or 0x4E00 <= codepoint <= 0x9FFF
        or 0xF900 <= codepoint <= 0xFAFF
    )


def _four_digit_to_chinese(value: int) -> str:
    if 10 <= value < 20:
        remainder = value - 10
        return "十" + (CHINESE_DIGITS[remainder] if remainder else "")
    units = ((1000, "千"), (100, "百"), (10, "十"), (1, ""))
    result: list[str] = []
    pending_zero = False
    remaining = value
    for unit_value, unit_text in units:
        digit = remaining // unit_value
        remaining %= unit_value
        if digit:
            if pending_zero and result:
                result.append("零")
            result.append(CHINESE_DIGITS[digit] + unit_text)
            pending_zero = False
        elif result and remaining:
            pending_zero = True
    return "".join(result)


def integer_to_chinese(value: int) -> str:
    value = int(value)
    if value == 0:
        return "零"
    if value < 0:
        return "负" + integer_to_chinese(-value)

    group_units = ("", "万", "亿", "万亿")
    groups: list[int] = []
    remaining = value
    while remaining:
        groups.append(remaining % 10000)
        remaining //= 10000

    result: list[str] = []
    zero_between = False
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if group == 0:
            if result:
                zero_between = True
            continue
        if result and (zero_between or group < 1000):
            if not result[-1].endswith("零"):
                result.append("零")
        piece = _four_digit_to_chinese(group)
        if piece:
            result.append(piece + group_units[index])
        zero_between = False

    text = "".join(result)
    text = re.sub("零+", "零", text).strip("零")
    return text or "零"


def digits_to_chinese(text: str, *, keep_decimal: bool = False) -> str:
    pieces: list[str] = []
    for char in text:
        if char.isdigit():
            pieces.append(DIGIT_MAP[char])
        elif char == "." and keep_decimal:
            pieces.append("点")
        else:
            pieces.append(char)
    return "".join(pieces)


def arabic_number_to_chinese(text: str) -> str:
    if "." in text:
        integer_part, decimal_part = text.split(".", 1)
        return (
            integer_to_chinese(int(integer_part))
            + "点"
            + digits_to_chinese(decimal_part)
        )
    try:
        return integer_to_chinese(int(text))
    except ValueError:
        return digits_to_chinese(text)


def time_to_chinese(hour_text: str, minute_text: str) -> str:
    hour = int(hour_text)
    minute = int(minute_text)
    if minute == 0:
        return integer_to_chinese(hour) + "点整"
    if minute < 10:
        minute_reading = "零" + integer_to_chinese(minute)
    else:
        minute_reading = integer_to_chinese(minute)
    return integer_to_chinese(hour) + "点" + minute_reading + "分"


def split_sentences(text: str) -> list[SentenceSlice]:
    slices: list[SentenceSlice] = []
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in SENTENCE_END:
            end = index + 1
            slices.append(_trim_slice(text, start, end))
            start = end
        elif char in "\r\n":
            if start < index:
                slices.append(_trim_slice(text, start, index))
            start = index + 1
        index += 1
    if start < len(text):
        slices.append(_trim_slice(text, start, len(text)))
    return [item for item in slices if item.text]


def _trim_slice(text: str, start: int, end: int) -> SentenceSlice:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return SentenceSlice(text=text[start:end], start_char=start, end_char=end)


class ChineseTokenizer:
    def __init__(self, dictionary: PhonemeDictionary) -> None:
        self.dictionary = dictionary
        inventory: dict[str, str] = dict(BUILTIN_WORDS)
        inventory.update(dictionary.words)
        self.word_inventory = sorted(
            inventory.items(), key=lambda item: (-len(item[0]), item[0])
        )
        self.inventory = inventory

    def tokenize_sentence(
        self, sentence: SentenceSlice, sentence_id: str
    ) -> TokenizeResult:
        text = sentence.text
        tokens: list[Token] = []
        diagnostics: list[Diagnostic] = []
        index = 0
        while index < len(text):
            char = text[index]
            if char.isspace():
                index += 1
                continue

            time_match = TIME_RE.match(text, index)
            if time_match:
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=time_match.group(0),
                    spoken=time_to_chinese(
                        time_match.group(1), time_match.group(2)
                    ),
                    pos="TIME",
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + time_match.end(),
                    kind="time",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index = time_match.end()
                continue

            flight_match = FLIGHT_RE.match(text, index)
            if flight_match:
                raw = flight_match.group(0)
                spoken = self._flight_spoken(raw)
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=raw,
                    spoken=spoken,
                    pos="FLIGHT",
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + flight_match.end(),
                    kind="flight",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index = flight_match.end()
                continue

            classifier_match = CHINESE_NUMBER_WITH_CLASSIFIER_RE.match(text, index)
            if classifier_match:
                raw = classifier_match.group(0)
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=raw,
                    spoken=raw,
                    pos="CD",
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + classifier_match.end(),
                    kind="number",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index = classifier_match.end()
                continue

            arabic_match = ARABIC_NUMBER_RE.match(text, index)
            if arabic_match:
                raw = arabic_match.group(0)
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=raw,
                    spoken=arabic_number_to_chinese(raw),
                    pos="CD",
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + arabic_match.end(),
                    kind="number",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index = arabic_match.end()
                continue

            number_match = CHINESE_NUMBER_RE.match(text, index)
            if number_match:
                raw = number_match.group(0)
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=raw,
                    spoken=raw,
                    pos="CD",
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + number_match.end(),
                    kind="number",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index = number_match.end()
                continue

            if char in PUNCTUATION:
                tokens.append(
                    Token(
                        index=len(tokens),
                        sentence_id=sentence_id,
                        text=char,
                        spoken="",
                        pos="PUNC",
                        start_char=sentence.start_char + index,
                        end_char=sentence.start_char + index + 1,
                        kind="punctuation",
                    )
                )
                index += 1
                continue

            if char.isascii() and char.isalpha():
                latin_match = LATIN_WORD_RE.match(text, index)
                assert latin_match is not None
                raw = latin_match.group(0)
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=raw,
                    spoken=" ".join(raw.upper()),
                    pos="X",
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + latin_match.end(),
                    kind="latin",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index = latin_match.end()
                continue

            if is_cjk(char):
                matched_word = ""
                matched_pos = "N"
                for word, pos in self.word_inventory:
                    if text.startswith(word, index):
                        matched_word = word
                        matched_pos = pos
                        break
                if not matched_word:
                    matched_word = char
                    matched_pos = self._infer_single_char_pos(char)
                token = self._make_token(
                    sentence_id=sentence_id,
                    token_index=len(tokens),
                    text_value=matched_word,
                    spoken=matched_word,
                    pos=matched_pos,
                    start_char=sentence.start_char + index,
                    end_char=sentence.start_char + index + len(matched_word),
                    kind="word" if len(matched_word) > 1 else "char",
                    diagnostics=diagnostics,
                    text_offset=index,
                )
                tokens.append(token)
                index += len(matched_word)
                continue

            token = self._make_token(
                sentence_id=sentence_id,
                token_index=len(tokens),
                text_value=char,
                spoken=char,
                pos="X",
                start_char=sentence.start_char + index,
                end_char=sentence.start_char + index + 1,
                kind="symbol",
                diagnostics=diagnostics,
                text_offset=index,
                force_fallback=True,
            )
            tokens.append(token)
            index += 1

        return TokenizeResult(tokens=tokens, diagnostics=diagnostics)

    def _make_token(
        self,
        *,
        sentence_id: str,
        token_index: int,
        text_value: str,
        spoken: str,
        pos: str,
        start_char: int,
        end_char: int,
        kind: str,
        diagnostics: list[Diagnostic],
        text_offset: int,
        force_fallback: bool = False,
    ) -> Token:
        syllables: list[Syllable] = []
        for char in spoken:
            if char.isspace():
                continue
            if is_cjk(char):
                reading = self.dictionary.lookup_char(char)
            elif char.isascii() and char.isalpha():
                reading = self.dictionary.lookup_latin(char)
            else:
                reading = self.dictionary.lookup_char(char)
            if force_fallback and reading.source == "generic-fallback":
                reading.low_confidence = True
            syllables.append(
                Syllable(
                    index=-1,
                    sentence_id=sentence_id,
                    token_index=token_index,
                    text=char,
                    pinyin=reading.pinyin,
                    phonemes=reading.phonemes,
                    pos=pos,
                    low_confidence=reading.low_confidence,
                )
            )
            if reading.low_confidence:
                code = (
                    ErrorCode.DICT_PHONEME_MISSING
                    if reading.source.startswith("generic")
                    or reading.source.startswith("single-char")
                    or "->generic" in reading.source
                    else ErrorCode.PHONEME_FALLBACK
                )
                diagnostics.append(
                    diagnostic(
                        code,
                        Severity.WARNING,
                        f"字符“{char}”未获得高置信读音，已采用 {reading.source} 近似为 {reading.pinyin}。",
                        action="在 characters / components / single_char_fallback 中补充读音。",
                        sentence_id=sentence_id,
                        token_index=token_index,
                    )
                )
        return Token(
            index=token_index,
            sentence_id=sentence_id,
            text=text_value,
            spoken=spoken,
            pos=pos,
            start_char=start_char,
            end_char=end_char,
            kind=kind,
            syllables=syllables,
        )

    def _flight_spoken(self, raw: str) -> str:
        letters: list[str] = []
        digits: list[str] = []
        for char in raw:
            if char.isalpha():
                letters.append(char.upper())
            elif char.isdigit():
                digits.append(DIGIT_MAP[char])
        prefix = " ".join(letters)
        suffix = "".join(digits)
        if prefix and suffix:
            return prefix + " " + suffix
        return prefix or suffix or raw

    def _infer_single_char_pos(self, char: str) -> str:
        if char in NUMBER_CHARS:
            return "CD"
        entry = self.dictionary.characters.get(char)
        if entry and isinstance(entry, dict) and entry.get("pos"):
            return str(entry["pos"])
        return "N"
