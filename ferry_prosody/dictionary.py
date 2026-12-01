from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import ErrorCode, Severity, diagnostic
from .models import Diagnostic


PINYIN_INITIALS = (
    "zh",
    "ch",
    "sh",
    "b",
    "p",
    "m",
    "f",
    "d",
    "t",
    "n",
    "l",
    "g",
    "k",
    "h",
    "j",
    "q",
    "x",
    "r",
    "z",
    "c",
    "s",
    "y",
    "w",
)


@dataclass(slots=True)
class Reading:
    pinyin: str
    phonemes: list[str]
    low_confidence: bool
    source: str


@dataclass(slots=True)
class DictionaryLoadResult:
    dictionary: "PhonemeDictionary"
    diagnostics: list[Diagnostic] = field(default_factory=list)


def split_pinyin(pinyin: str) -> list[str]:
    normalized = pinyin.strip().lower().replace("ü", "v")
    match = re.search(r"([1-5])$", normalized)
    tone = match.group(1) if match else "5"
    base = normalized[: -1] if match else normalized
    if not base:
        return ["?", tone]
    initial = ""
    for candidate in PINYIN_INITIALS:
        if base.startswith(candidate):
            initial = candidate
            break
    if initial:
        final = base[len(initial) :]
    else:
        final = base
    result: list[str] = []
    if initial:
        result.append(initial)
    result.append(final or "?")
    result.append(tone)
    return result


def _normalize_phonemes(value: Any) -> list[str] | None:
    if isinstance(value, str):
        pieces = [
            item
            for item in re.split(r"[\s,|/+_-]+", value.strip())
            if item
        ]
        return pieces or None
    if isinstance(value, (list, tuple)):
        pieces = [str(item).strip() for item in value if str(item).strip()]
        return pieces or None
    return None


class PhonemeDictionary:
    def __init__(
        self,
        *,
        characters: dict[str, dict[str, Any]] | None = None,
        syllable_phonemes: dict[str, list[str]] | None = None,
        words: dict[str, str] | None = None,
        components: dict[str, str] | None = None,
        single_char_fallback: dict[str, Any] | None = None,
        latin: dict[str, Any] | None = None,
        generic_fallback: list[str] | None = None,
    ) -> None:
        self.characters = characters or {}
        self.syllable_phonemes = syllable_phonemes or {}
        self.words = words or {}
        self.components = components or {}
        self.single_char_fallback = single_char_fallback or {}
        self.latin = latin or {}
        self.generic_fallback = generic_fallback or ["?", "5"]
        self._fallback_cache: dict[str, Reading] = {}

    @classmethod
    def load(cls, path: str | Path) -> DictionaryLoadResult:
        source = Path(path)
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            diag = diagnostic(
                ErrorCode.DICTIONARY_INVALID,
                Severity.ERROR,
                f"无法读取音素词典 {source}: {exc}",
                recoverable=False,
                action="修正词典路径或 JSON 格式后重新运行。",
            )
            raise DictionaryLoadError([diag]) from exc

        if not isinstance(payload, dict):
            diag = diagnostic(
                ErrorCode.DICTIONARY_INVALID,
                Severity.ERROR,
                "音素词典顶层必须是 JSON 对象。",
                recoverable=False,
            )
            raise DictionaryLoadError([diag])

        diagnostics: list[Diagnostic] = []
        syllable_phonemes: dict[str, list[str]] = {}
        raw_syllable_phonemes = payload.get("syllable_phonemes") or {}
        if not isinstance(raw_syllable_phonemes, Mapping):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DICTIONARY_INVALID,
                    Severity.WARNING,
                    "syllable_phonemes 必须是 JSON 对象，已忽略该节。",
                    action="将 syllable_phonemes 改为 音节 -> 音素数组 的映射。",
                )
            )
            raw_syllable_phonemes = {}
        for key, value in raw_syllable_phonemes.items():
            phonemes = _normalize_phonemes(value)
            if phonemes:
                syllable_phonemes[str(key).strip().lower().replace("ü", "v")] = phonemes
            else:
                diagnostics.append(
                    diagnostic(
                        ErrorCode.DICT_PHONEME_MISSING,
                        Severity.WARNING,
                        f"音节 {key} 的音素序列为空，将使用声韵母拆分近似。",
                        action="补充 syllable_phonemes 条目。",
                    )
                )

        characters: dict[str, dict[str, Any]] = {}
        raw_characters = payload.get("characters") or {}
        if not isinstance(raw_characters, Mapping):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DICTIONARY_INVALID,
                    Severity.WARNING,
                    "characters 必须是 JSON 对象，已忽略该节。",
                    action="将 characters 改为 汉字 -> 读音对象 的映射。",
                )
            )
            raw_characters = {}
        for key, value in raw_characters.items():
            char = str(key)
            if isinstance(value, str):
                raw: dict[str, Any] = {"pinyin": value}
            elif isinstance(value, dict):
                raw = dict(value)
            else:
                diagnostics.append(
                    diagnostic(
                        ErrorCode.DICT_PHONEME_MISSING,
                        Severity.WARNING,
                        f"字符 {char} 的词典值格式无效，将走回退链。",
                        action="使用 pinyin 或 phonemes 字段描述读音。",
                    )
                )
                continue
            readings = raw.get("readings")
            if isinstance(readings, list) and readings:
                first = readings[0]
                if isinstance(first, dict):
                    raw = {**raw, **first}
            characters[char] = raw

        words: dict[str, str] = {}
        raw_words = payload.get("words") or {}
        if not isinstance(raw_words, Mapping):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DICTIONARY_INVALID,
                    Severity.WARNING,
                    "words 必须是 JSON 对象，已忽略该节。",
                    action="将 words 改为 词 -> 词性 的映射。",
                )
            )
            raw_words = {}
        for key, value in raw_words.items():
            if isinstance(value, dict):
                pos = str(value.get("pos", "N"))
            else:
                pos = str(value)
            words[str(key)] = pos

        raw_components = payload.get("components") or {}
        if not isinstance(raw_components, Mapping):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DICTIONARY_INVALID,
                    Severity.WARNING,
                    "components 必须是 JSON 对象，已忽略该节。",
                    action="将 components 改为 汉字 -> 部件/近音字 的映射。",
                )
            )
            raw_components = {}
        components = {
            str(key): str(value)
            for key, value in raw_components.items()
        }
        raw_fallback = payload.get("single_char_fallback") or {}
        raw_latin = payload.get("latin") or {}
        if not isinstance(raw_fallback, Mapping):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DICTIONARY_INVALID,
                    Severity.WARNING,
                    "single_char_fallback 必须是 JSON 对象，已忽略该节。",
                    action="将 single_char_fallback 改为 汉字 -> 读音 的映射。",
                )
            )
            raw_fallback = {}
        if not isinstance(raw_latin, Mapping):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DICTIONARY_INVALID,
                    Severity.WARNING,
                    "latin 必须是 JSON 对象，已忽略该节。",
                    action="将 latin 改为 字母 -> 读音 的映射。",
                )
            )
            raw_latin = {}
        single_char_fallback = dict(raw_fallback)
        latin = dict(raw_latin)
        generic_fallback = _normalize_phonemes(
            payload.get("generic_fallback") or ["?", "5"]
        ) or ["?", "5"]

        return DictionaryLoadResult(
            dictionary=cls(
                characters=characters,
                syllable_phonemes=syllable_phonemes,
                words=words,
                components=components,
                single_char_fallback=single_char_fallback,
                latin=latin,
                generic_fallback=generic_fallback,
            ),
            diagnostics=diagnostics,
        )

    def word_inventory(self) -> list[tuple[str, str]]:
        return sorted(self.words.items(), key=lambda item: (-len(item[0]), item[0]))

    def lookup_latin(self, char: str) -> Reading:
        key = char.upper()
        entry = self.latin.get(key) or self.latin.get(char)
        if entry is not None:
            return self._reading_from_entry(
                entry,
                fallback_pinyin=key.lower(),
                source=f"latin:{key}",
                force_low=False,
            )
        reading = Reading(
            pinyin=key.lower(),
            phonemes=[key.lower(), "5"],
            low_confidence=True,
            source="latin-fallback",
        )
        return reading

    def lookup_char(self, char: str) -> Reading:
        entry = self.characters.get(char)
        if entry is not None:
            reading = self._reading_from_entry(
                entry,
                fallback_pinyin="",
                source=f"char:{char}",
                force_low=False,
            )
            if reading is not None:
                if reading.low_confidence:
                    alternate = self._component_or_fallback(
                        char, original_source=reading.source
                    )
                    if alternate.source != "generic-fallback":
                        return alternate
                    return reading
                return reading

        component = self.components.get(char)
        if component:
            reading = self._lookup_component(char, component)
            if reading is not None:
                return reading

        entry = self.single_char_fallback.get(char)
        if entry is not None:
            reading = self._reading_from_entry(
                entry,
                fallback_pinyin="",
                source=f"single-char-fallback:{char}",
                force_low=True,
            )
            if reading is not None:
                return reading

        return Reading(
            pinyin="?",
            phonemes=list(self.generic_fallback),
            low_confidence=True,
            source="generic-fallback",
        )

    def _component_or_fallback(self, char: str, *, original_source: str) -> Reading:
        component = self.components.get(char)
        if component:
            reading = self._lookup_component(char, component)
            if reading is not None:
                return reading
        entry = self.single_char_fallback.get(char)
        if entry is not None:
            reading = self._reading_from_entry(
                entry,
                fallback_pinyin="",
                source=f"single-char-fallback:{char}",
                force_low=True,
            )
            if reading is not None:
                return reading
        return Reading(
            pinyin="?",
            phonemes=list(self.generic_fallback),
            low_confidence=True,
            source=f"{original_source}->generic-fallback",
        )

    def _lookup_component(self, char: str, component: str) -> Reading | None:
        entry = self.characters.get(component)
        if entry is None:
            return None
        reading = self._reading_from_entry(
            entry,
            fallback_pinyin="",
            source=f"component:{char}->{component}",
            force_low=True,
        )
        return reading

    def _reading_from_entry(
        self,
        entry: Any,
        *,
        fallback_pinyin: str,
        source: str,
        force_low: bool,
    ) -> Reading | None:
        pinyin = fallback_pinyin
        phonemes: list[str] | None = None
        low = force_low
        if isinstance(entry, str):
            pinyin = entry.strip()
        elif isinstance(entry, (list, tuple)):
            phonemes = _normalize_phonemes(entry)
        elif isinstance(entry, dict):
            pinyin = str(entry.get("pinyin", pinyin)).strip()
            phonemes = _normalize_phonemes(entry.get("phonemes"))
            if "confidence" in entry:
                try:
                    low = low or float(entry["confidence"]) < 0.75
                except (TypeError, ValueError):
                    pass
            if bool(entry.get("low_confidence", False)):
                low = True
            if not phonemes and entry.get("syllables"):
                syllables = entry["syllables"]
                if isinstance(syllables, list) and syllables:
                    nested = self.syllable_phonemes.get(
                        str(syllables[0]).lower().replace("ü", "v")
                    )
                    if nested:
                        phonemes = list(nested)
        else:
            return None

        normalized_pinyin = pinyin.lower().replace("ü", "v")
        if not phonemes and normalized_pinyin:
            phonemes = self.syllable_phonemes.get(normalized_pinyin)
            if not phonemes:
                phonemes = split_pinyin(normalized_pinyin)
                low = True
        if not phonemes:
            return None
        return Reading(
            pinyin=normalized_pinyin or "?",
            phonemes=list(phonemes),
            low_confidence=low,
            source=source,
        )


class DictionaryLoadError(RuntimeError):
    def __init__(self, diagnostics: Iterable[Diagnostic]) -> None:
        self.diagnostics = list(diagnostics)
        super().__init__(self.diagnostics[0].message if self.diagnostics else "词典加载失败")
