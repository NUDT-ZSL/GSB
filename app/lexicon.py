from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np

from .config import LEXICON_PATH, N_MELS
from .errors import MissingDictionaryEntryError


SENTENCE_END_CHARS = set("。！？!?；;\n\r")
WORD_BOUNDARY_CHARS = set("，,、：:（）()《》〈〉“”\"' \t　")


@dataclass(frozen=True)
class PhonemeReference:
    name: str
    category: str
    base: str
    reference: np.ndarray
    expected_duration_ms: float
    f0_hz: float | None
    f0_slope_semitone_per_sec: float
    articulation: str


@dataclass(frozen=True)
class PronunciationVariant:
    variant_id: str
    phonemes: tuple[str, ...]


@dataclass(frozen=True)
class Lexicon:
    phonemes: dict[str, PhonemeReference]
    entries: dict[str, tuple[PronunciationVariant, ...]]
    version: str
    max_entry_length: int

    def candidates_for(self, word: str) -> tuple[PronunciationVariant, ...]:
        return self.entries[word]


@dataclass
class TargetWord:
    word_index: int
    sentence_index: int
    text: str
    char_start: int
    char_end: int
    variants: tuple[PronunciationVariant, ...]


@dataclass
class ExpandedTarget:
    text: str
    words: list[dict[str, Any]]
    sentences: list[dict[str, Any]]
    variants: list[list[PronunciationVariant]]
    phoneme_count: int
    char_positions: list[int]

    def candidate_phoneme_sequences(
        self, *, max_candidates: int = 64
    ) -> list[tuple[PronunciationVariant, ...]]:
        combinations = product(*self.variants)
        result = []
        for combination in combinations:
            result.append(tuple(combination))
            if len(result) >= max_candidates:
                break
        return result

    def materialize(
        self, combination: tuple[PronunciationVariant, ...]
    ) -> list[dict[str, Any]]:
        phonemes: list[dict[str, Any]] = []
        for word_index, variant in enumerate(combination):
            word = self.words[word_index]
            for local_index, phoneme in enumerate(variant.phonemes):
                phonemes.append(
                    {
                        "index": len(phonemes),
                        "phoneme": phoneme,
                        "word_index": word_index,
                        "word": word["text"],
                        "sentence_index": word["sentence_index"],
                        "variant_id": variant.variant_id,
                        "local_phoneme_index": local_index,
                        "char_start": word["char_start"],
                        "char_end": word["char_end"],
                    }
                )
        return phonemes


@lru_cache(maxsize=1)
def _load_cached(path_string: str, mtime_ns: int) -> Lexicon:
    del mtime_ns
    path = Path(path_string)
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    raw_phonemes = payload.get("phonemes", {})
    if not isinstance(raw_phonemes, dict) or not raw_phonemes:
        raise ValueError("lexicon must contain a non-empty phonemes object")

    phonemes: dict[str, PhonemeReference] = {}
    for name, data in raw_phonemes.items():
        reference = np.asarray(data.get("reference", []), dtype=np.float64)
        if reference.shape != (N_MELS,) or not np.all(np.isfinite(reference)):
            raise ValueError(
                f"phoneme {name!r} reference must contain {N_MELS} finite numbers"
            )
        norm = float(np.linalg.norm(reference))
        if norm <= 1e-12:
            raise ValueError(f"phoneme {name!r} reference has zero norm")
        reference = reference / norm
        f0 = data.get("f0_hz")
        phonemes[name] = PhonemeReference(
            name=name,
            category=str(data.get("category", "final")),
            base=str(data.get("base", name)),
            reference=reference,
            expected_duration_ms=float(data.get("expected_duration_ms", 120.0)),
            f0_hz=float(f0) if f0 is not None else None,
            f0_slope_semitone_per_sec=float(
                data.get("f0_slope_semitone_per_sec", 0.0)
            ),
            articulation=str(data.get("articulation", "")),
        )

    raw_entries = payload.get("entries", {})
    if not isinstance(raw_entries, dict) or not raw_entries:
        raise ValueError("lexicon must contain a non-empty entries object")

    entries: dict[str, tuple[PronunciationVariant, ...]] = {}
    for word, raw_variants in raw_entries.items():
        if isinstance(raw_variants, dict):
            raw_variants = raw_variants.get("variants", [])
        if isinstance(raw_variants, list) and raw_variants and isinstance(
            raw_variants[0], str
        ):
            raw_variants = [raw_variants]

        variants: list[PronunciationVariant] = []
        for index, item in enumerate(raw_variants):
            if isinstance(item, list):
                phones = item
                variant_id = f"{word}:{index + 1}"
            elif isinstance(item, dict):
                phones = item.get("phonemes", [])
                variant_id = str(item.get("id") or f"{word}:{index + 1}")
            else:
                raise ValueError(f"invalid pronunciation variant for {word!r}")
            if not phones:
                raise ValueError(f"empty pronunciation variant for {word!r}")
            for phoneme in phones:
                if phoneme not in phonemes:
                    raise ValueError(
                        f"entry {word!r} references undefined phoneme {phoneme!r}"
                    )
            variants.append(
                PronunciationVariant(
                    variant_id=variant_id, phonemes=tuple(str(p) for p in phones)
                )
            )
        if not variants:
            raise ValueError(f"entry {word!r} has no pronunciation variants")
        entries[word] = tuple(variants)

    max_entry_length = max(len(word) for word in entries)
    return Lexicon(
        phonemes=phonemes,
        entries=entries,
        version=str(payload.get("version", "unknown")),
        max_entry_length=max_entry_length,
    )


def load_lexicon(path: Path | str = LEXICON_PATH) -> Lexicon:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"phoneme lexicon not found: {path}")
    return _load_cached(str(path.resolve()), path.stat().st_mtime_ns)


def expand_target(text: str, lexicon: Lexicon) -> ExpandedTarget:
    """Longest-match word expansion that never drops an unknown token."""

    if not text or not text.strip():
        raise ValueError("target text must not be empty")

    words: list[TargetWord] = []
    sentences: list[dict[str, Any]] = [
        {"index": 0, "text": "", "word_indices": [], "char_start": 0}
    ]
    current_sentence = 0
    position = 0
    length = len(text)

    while position < length:
        char = text[position]
        if char in SENTENCE_END_CHARS:
            sentences[current_sentence]["text"] += char
            current_sentence += 1
            sentences.append(
                {
                    "index": current_sentence,
                    "text": "",
                    "word_indices": [],
                    "char_start": position + 1,
                }
            )
            position += 1
            continue
        if char in WORD_BOUNDARY_CHARS or char.isspace():
            sentences[current_sentence]["text"] += char
            position += 1
            continue

        match = None
        upper = min(length, position + lexicon.max_entry_length)
        for end in range(upper, position, -1):
            candidate = text[position:end]
            if candidate in lexicon.entries:
                match = candidate
                break
        if match is None:
            unknown_end = position + 1
            while (
                unknown_end < length
                and text[unknown_end] not in SENTENCE_END_CHARS
                and text[unknown_end] not in WORD_BOUNDARY_CHARS
                and not text[unknown_end].isspace()
            ):
                unknown_end += 1
            unknown = text[position:unknown_end]
            raise MissingDictionaryEntryError(
                unknown, position, sentence_index=current_sentence
            )

        word_index = len(words)
        target_word = TargetWord(
            word_index=word_index,
            sentence_index=current_sentence,
            text=match,
            char_start=position,
            char_end=position + len(match),
            variants=lexicon.entries[match],
        )
        words.append(target_word)
        sentence = sentences[current_sentence]
        sentence["word_indices"].append(word_index)
        sentence["text"] += match
        position += len(match)

    empty_sentences = [
        sentence
        for sentence in sentences
        if sentence["word_indices"] and not sentence["text"].strip()
    ]
    if empty_sentences:
        raise ValueError("target text contains an empty sentence")
    sentences = [
        sentence
        for sentence in sentences
        if sentence["word_indices"] or sentence["text"].strip()
    ]
    for index, sentence in enumerate(sentences):
        sentence["index"] = index
        sentence["char_start"] = min(
            (words[word_index].char_start for word_index in sentence["word_indices"]),
            default=sentence["char_start"],
        )
        sentence["char_end"] = max(
            (words[word_index].char_end for word_index in sentence["word_indices"]),
            default=sentence["char_start"],
        )

    word_payloads = []
    for word in words:
        word_payloads.append(
            {
                "word_index": word.word_index,
                "sentence_index": word.sentence_index,
                "text": word.text,
                "char_start": word.char_start,
                "char_end": word.char_end,
                "variants": [
                    {
                        "id": variant.variant_id,
                        "phonemes": list(variant.phonemes),
                        "phoneme_count": len(variant.phonemes),
                    }
                    for variant in word.variants
                ],
            }
        )

    variant_lists = [list(word.variants) for word in words]
    max_phoneme_count = max(
        (len(variant.phonemes) for variants in variant_lists for variant in variants),
        default=0,
    )
    return ExpandedTarget(
        text=text,
        words=word_payloads,
        sentences=sentences,
        variants=variant_lists,
        phoneme_count=max_phoneme_count,
        char_positions=[word.char_start for word in words],
    )

