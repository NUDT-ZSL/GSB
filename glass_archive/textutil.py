from __future__ import annotations

import re
import unicodedata
from typing import Iterable, List, Tuple


DASHES = "‐‑‒–—―﹣－﹘"
_DASH_TABLE = str.maketrans({char: "-" for char in DASHES})


def normalize_surface(value: str) -> str:
    """Normalize only for matching; original text is retained everywhere else."""
    text = unicodedata.normalize("NFKC", value).translate(_DASH_TABLE)
    text = text.strip().lower()
    text = re.sub(r"[\s\u3000]+", "", text)
    return text


def normalize_compare(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).strip()
    text = re.sub(r"[\s\u3000]+", "", text)
    return text


def split_sentences(text: str) -> List[Tuple[str, int, int]]:
    """Split at sentence-final punctuation, preserving exact source offsets.

    Start offsets are zero-based. End offsets are exclusive. Closing quotation
    marks immediately following a terminator stay with that sentence.
    """
    if not text:
        return []

    terminators = "。！？!?"
    closers = "”’」』》】）)]〕〗"
    parts: List[Tuple[str, int, int]] = []
    cursor = 0
    length = len(text)
    index = 0

    while index < length:
        if text[index] in terminators:
            end = index + 1
            while end < length and text[end] in terminators + closers:
                end += 1
            segment = text[cursor:end]
            if segment.strip():
                parts.append((segment, cursor, end))
            cursor = end
            index = end
        else:
            index += 1

    if cursor < length:
        segment = text[cursor:length]
        if segment.strip():
            parts.append((segment, cursor, length))

    return parts


def char_window(text: str, start: int, end: int, radius: int = 22) -> Tuple[str, int, int]:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    snippet = text[left:right]
    if left < start:
        snippet = "…" + snippet
    if right > end:
        snippet = snippet + "…"
    return snippet, left, right


def split_list(value: object) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    return [part.strip() for part in re.split(r"[|、,，;；/]+", text) if part.strip()]


def unique_join(values: Iterable[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for value in values:
        key = normalize_surface(value)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result
