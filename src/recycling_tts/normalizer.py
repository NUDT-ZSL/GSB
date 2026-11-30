"""告警文本正则化器。

职责：
1. 把物料编号、重量单位（吨/千克/百分比）、温度数字、班次时段转换为可发音中文；
2. 依据发音词典对多音字按词上下文选定读音；
3. 输出逐句的汉字、拼音与声调序列；
4. 非法/未登录字符按告警等级标注为跳过（E1003），不崩溃。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ErrorCode, TtsError, make_skip_warning

DIGIT = "零一二三四五六七八九"

SENTENCE_SPLIT_RE = re.compile(r"[。！？?]")
CLAUSE_PUNCT = {
    "，": "comma",
    ",": "comma",
    "；": "semicolon",
    ";": "semicolon",
    "：": "colon",
    ":": "colon",
    "！": "exclaim",
    "!": "exclaim",
    "。": "period",
    "？": "period",
    "?": "period",
}


def _read_int(number: int) -> list[str]:
    """整数转中文数字（覆盖 0-9999，告警领域足够；逐位读法用于编号）。"""
    if number == 0:
        return ["零"]
    if number < 10:
        return [DIGIT[number]]
    if number < 20:
        out = ["十"]
        if number % 10:
            out.append(DIGIT[number % 10])
        return out
    if number < 100:
        tens, ones = divmod(number, 10)
        out = [DIGIT[tens], "十"]
        if ones:
            out.append(DIGIT[ones])
        return out
    if number < 1000:
        hundreds, rest = divmod(number, 100)
        out = [DIGIT[hundreds], "百"]
        if rest == 0:
            return out
        if rest < 10:
            out.append("零")
            out.append(DIGIT[rest])
        elif rest < 20:
            out.append("一")
            out.extend(_read_int(rest))
        else:
            out.extend(_read_int(rest))
        return out
    thousands, rest = divmod(number, 1000)
    out = [DIGIT[thousands], "千"]
    if rest:
        if rest < 100:
            out.append("零")
        out.extend(_read_int(rest))
    return out


def _read_decimal(text: str) -> list[str]:
    """小数（如 18.5、86.5）转中文：整数部分 + 点 + 逐位小数。"""
    integer_part, _, fractional = text.partition(".")
    out = _read_int(int(integer_part or "0"))
    if fractional:
        out.append("点")
        out.extend(DIGIT[int(ch)] for ch in fractional)
    return out


def _read_digits(text: str) -> list[str]:
    """编号/时钟数字逐位读法（07 -> 零七，08 -> 零八）。"""
    return [DIGIT[int(ch)] if ch.isdigit() else ch for ch in text]


@dataclass
class NormalizedSentence:
    index: int
    hanzi: list[str]
    pinyin: list[str]
    tones: list[int]
    punctuation: list[dict[str, Any]]
    clause_breaks: list[int]
    skipped: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "hanzi": self.hanzi,
            "pinyin": self.pinyin,
            "tones": self.tones,
            "punctuation": self.punctuation,
            "clause_breaks": self.clause_breaks,
            "skipped": self.skipped,
        }


class TextNormalizer:
    def __init__(self, dictionary_path: str | Path, normalizer_version: str = "norm-1.0.0"):
        with open(dictionary_path, encoding="utf-8") as handle:
            self.dictionary = json.load(handle)
        self.dictionary_version = self.dictionary["dictionary_version"]
        self.normalizer_version = normalizer_version
        self.chars: dict[str, str] = self.dictionary["characters"]
        self.letters: dict[str, str] = self.dictionary["letters"]
        self.polyphone_rules = self.dictionary["polyphone_rules"]

    # ------------------------------------------------------------------
    # 文本层转换：数字/单位/温度/时段 -> 可发音汉字串
    # ------------------------------------------------------------------
    def expand(self, text: str) -> str:
        """把符号化文本展开为纯中文可发音串（保留中文标点）。"""
        text = text.replace("％", "%").replace("°C", "℃").replace("℃", "℃")

        # 温度：86.5℃ / 86.5°C
        text = re.sub(
            r"(\d+(?:\.\d+)?)\s*℃",
            lambda m: "".join(_read_decimal(m.group(1))) + "摄氏度",
            text,
        )

        # 百分比：18.5% / 12%
        text = re.sub(
            r"(\d+(?:\.\d+)?)\s*%",
            lambda m: "百分之" + "".join(_read_decimal(m.group(1))),
            text,
        )

        # 重量：千克 / kg / 吨 / t
        text = re.sub(r"(\d+(?:\.\d+)?)\s*(?:千克|kg|KG)",
                      lambda m: "".join(_read_decimal(m.group(1))) + "千克", text)
        text = re.sub(r"(\d+(?:\.\d+)?)\s*(?:吨|t|T)",
                      lambda m: "".join(_read_decimal(m.group(1))) + "吨", text)

        # 班次时段 08:00-12:00 / 08:00—12:00 -> 八点至十二点
        def _clock(match: re.Match[str]) -> str:
            start = _read_clock(match.group(1), match.group(2))
            end = _read_clock(match.group(3), match.group(4))
            return start + "至" + end

        text = re.sub(
            r"(\d{1,2}):(\d{2})\s*[-—~～至]\s*(\d{1,2}):(\d{2})",
            _clock,
            text,
        )

        # 物料编号 WL-07 -> 编号零七号（字母逐字母读，数字逐位，末尾补“号”）
        text = re.sub(
            r"(?<![A-Za-z0-9])([A-Za-z]{1,4})-(\d{1,4})(?![A-Za-z0-9])",
            self._expand_material_code,
            text,
        )

        # 剩余小数与整数
        text = re.sub(r"\d+\.\d+", lambda m: "".join(_read_decimal(m.group())), text)
        text = re.sub(r"\d+", lambda m: "".join(_read_int(int(m.group()))), text)
        return text

    def _expand_material_code(self, match: re.Match[str]) -> str:
        letters, number = match.group(1), match.group(2)
        # 每个字母用单个私有区占位符表示，规范化阶段再展开成多音节字母名，
        # 避免在中文串里残留 ASCII 字母被二次处理。
        placeholders = "".join(chr(0xE000 + ord(ch.upper()) - ord("A")) for ch in letters)
        return placeholders + "".join(_read_digits(number)) + "号"

    # ------------------------------------------------------------------
    # 词典查询与多音字消歧
    # ------------------------------------------------------------------
    def _resolve_pinyin(self, hanzi_list: list[str]) -> tuple[list[str | None], list[int | None]]:
        pinyin: list[str | None] = []
        tones: list[int | None] = []
        joined = "".join(hanzi_list)
        for index, glyph in enumerate(hanzi_list):
            chosen = None
            for rule in self.polyphone_rules:
                if glyph == rule["char"] and rule["word"] in joined:
                    chosen = rule["pinyin"]
                    break
            if chosen is None:
                chosen = self.chars.get(glyph)
            if chosen is None and glyph in self.letters:
                chosen = self.letters[glyph].split()[0]
            if chosen is None:
                pinyin.append(None)
                tones.append(None)
            else:
                pinyin.append(chosen)
                tones.append(int(chosen[-1]))
        return pinyin, tones

    # ------------------------------------------------------------------
    def normalize(self, text: str, level: str = "NORMAL") -> dict[str, Any]:
        if text is None or not str(text).strip():
            raise TtsError(
                ErrorCode.E1001_EMPTY_TEXT,
                "告警文本为空，无法合成语音",
                fatal=True,
                context={"level": level},
            )
        expanded = self.expand(str(text))
        raw_sentences = self._split_sentences(expanded)

        sentences: list[NormalizedSentence] = []
        warnings: list[dict[str, Any]] = []
        global_index = 0
        for sentence_index, (fragment, terminator) in enumerate(raw_sentences):
            sentence = self._normalize_sentence(fragment, terminator, sentence_index,
                                                level, global_index)
            global_index += len(sentence.hanzi)
            warnings.extend(sentence.skipped)
            sentences.append(sentence)

        all_hanzi = [glyph for sentence in sentences for glyph in sentence.hanzi]
        if not all_hanzi:
            raise TtsError(
                ErrorCode.E1002_NO_PRONOUNCEABLE,
                "规范化后没有可发音内容（仅含数字单位之外的非法字符）",
                fatal=True,
                context={"level": level},
            )
        normalized_text = "".join(
            "".join(sentence.hanzi)
            + "".join(item["mark"] for item in sentence.punctuation)
            for sentence in sentences
        )
        return {
            "normalized_text": normalized_text,
            "sentences": [sentence.to_dict() for sentence in sentences],
            "warnings": warnings,
            "normalizer_version": self.normalizer_version,
            "dictionary_version": self.dictionary_version,
        }

    def _split_sentences(self, expanded: str) -> list[tuple[str, str]]:
        fragments: list[tuple[str, str]] = []
        start = 0
        for match in SENTENCE_SPLIT_RE.finditer(expanded):
            fragments.append((expanded[start:match.start()], match.group()))
            start = match.end()
        tail = expanded[start:]
        if tail.strip() or not fragments:
            fragments.append((tail, "。"))
        return [(fragment.strip(), term) for fragment, term in fragments if fragment.strip()]

    def _normalize_sentence(self, fragment: str, terminator: str, sentence_index: int,
                            level: str, global_offset: int) -> NormalizedSentence:
        hanzi: list[str] = []
        punctuation: list[dict[str, Any]] = []
        clause_breaks: list[int] = []
        skipped: list[dict[str, Any]] = []

        for glyph in fragment:
            if glyph.isspace():
                continue
            if glyph in CLAUSE_PUNCT:
                punctuation.append({"after_token": len(hanzi), "mark": glyph})
                continue
            if 0xE000 <= ord(glyph) <= 0xE019:
                hanzi.append(glyph)
                continue
            if not self._is_supported(glyph):
                warning = make_skip_warning(
                    ErrorCode.E1003_UNREGISTERED_GLYPH,
                    glyph,
                    global_offset + len(hanzi),
                    sentence_index,
                    level,
                    "未登录汉字" if self._is_cjk(glyph) else "非法字符",
                )
                skipped.append(warning)
                continue
            hanzi.append(glyph)

        if terminator:
            if punctuation and punctuation[-1]["after_token"] == len(hanzi):
                if punctuation[-1]["mark"] in "；;":
                    # 句末分号被句子终止符取代，避免出现“；。”双标点
                    punctuation[-1] = {"after_token": len(hanzi), "mark": terminator}
                elif punctuation[-1]["mark"] != terminator:
                    punctuation[-1] = {"after_token": len(hanzi), "mark": terminator}
            else:
                punctuation.append({"after_token": len(hanzi), "mark": terminator})
        if hanzi and not any(item["mark"] in "。！？" for item in punctuation):
            punctuation.append({"after_token": len(hanzi), "mark": "。"})

        pinyin, tones = self._resolve_pinyin(hanzi)
        # 展开多音节字母名（一个字母占位符 -> 多个拼音音节）
        expanded_hanzi: list[str] = []
        expanded_py: list[str] = []
        expanded_tone: list[int] = []
        for index, glyph in enumerate(hanzi):
            if 0xE000 <= ord(glyph) <= 0xE019:
                letter_name = chr(ord("A") + ord(glyph) - 0xE000)
                for syllable in self.letters[letter_name].split():
                    expanded_hanzi.append(glyph)
                    expanded_py.append(syllable)
                    expanded_tone.append(int(syllable[-1]))
            else:
                expanded_hanzi.append(glyph)
                expanded_py.append(pinyin[index])  # type: ignore[arg-type]
                expanded_tone.append(tones[index])  # type: ignore[arg-type]
        hanzi, pinyin, tones = expanded_hanzi, expanded_py, expanded_tone
        kept: list[str] = []
        kept_py: list[str] = []
        kept_tone: list[int] = []
        # 再次兜底：词典查询失败的字同样按 E1003 跳过
        for index, glyph in enumerate(hanzi):
            if pinyin[index] is None:
                skipped.append(make_skip_warning(
                    ErrorCode.E1003_UNREGISTERED_GLYPH, glyph,
                    global_offset + index, sentence_index, level, "未登录汉字"))
            else:
                kept.append(glyph)
                kept_py.append(pinyin[index])  # type: ignore[arg-type]
                kept_tone.append(tones[index])  # type: ignore[arg-type]
        # 标点 after_token 以“保留下来的音节数”为界；句末标点可能恰好落在边界上，
        # 此时指向最后一个音节（消费停顿用 after_index <= syllable_index 规则）。
        punctuation = [
            {**item,
             "after_token": max(0, min(item["after_token"], len(kept))
                                - (1 if item["after_token"] >= len(kept) else 0))}
            if item["after_token"] >= len(kept)
            else item
            for item in punctuation
        ]
        final_positions = {item["after_token"] for item in punctuation
                           if item["mark"] in "。！？?"}
        clause_breaks = [
            item["after_token"] for item in punctuation
            if item["after_token"] not in final_positions
        ]
        return NormalizedSentence(sentence_index, kept, kept_py, kept_tone,
                                  punctuation, clause_breaks, skipped)

    @staticmethod
    def _is_cjk(glyph: str) -> bool:
        return "\u4e00" <= glyph <= "\u9fff"

    def _is_supported(self, glyph: str) -> bool:
        return glyph in self.chars or glyph in self.letters


def _read_clock(hour: str, minute: str) -> str:
    out = "".join(_read_int(int(hour))) + "点"
    if int(minute):
        if int(minute) < 10:
            out += "零"
        out += "".join(_read_int(int(minute))) + "分"
    return out
