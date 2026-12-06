from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import jieba
import jieba.posseg as pseg

from .config import Catalog, TermEntry

jieba.setLogLevel(20)

_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|[零〇一二两三四五六七八九十百千万亿]+)"
_UNIT = (
    r"(?:%|％|‰|千克|公斤|毫升|毫克|公顷|小时|厘米|毫米|克|斤|份|袋|箱|亩|升|天|日|年|月|"
    r"℃|度|粒|个|株|kg|mg|ml|mL|cm|mm|g|L)"
)
_QUANTITY_RE = re.compile(_NUMBER + _UNIT, re.IGNORECASE)


@dataclass(frozen=True)
class NormalizedToken:
    source: str
    normalized: str
    pos: str
    start: int
    end: int
    kind: str
    canonical_terms: tuple[str, ...] = ()

    def as_dict(self, index: int) -> dict[str, Any]:
        return {
            "index": index,
            "text": self.source,
            "normalized": self.normalized,
            "pos": self.pos,
            "start": self.start,
            "end": self.end,
            "kind": self.kind,
            "canonical_terms": list(self.canonical_terms),
        }


class TermMatcher:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self._surfaces: dict[str, tuple[TermEntry, ...]] = {
            surface: tuple(entries)
            for surface, entries in catalog.alias_map.items()
        }
        self._max_surface_length = max((len(surface) for surface in self._surfaces), default=0)

    def match_at(self, text: str, start: int) -> tuple[int, TermEntry | None, tuple[TermEntry, ...]]:
        limit = min(len(text), start + self._max_surface_length)
        for end in range(limit, start, -1):
            surface = text[start:end]
            entries = self._surfaces.get(surface)
            if entries:
                rank = sorted(
                    entries,
                    key=lambda item: (
                        0 if item.predictable else 1,
                        {"seed": 0, "parent": 1, "quality": 2, "trait": 3}.get(item.kind, 2),
                        -len(item.aliases),
                        item.canonical,
                    ),
                )
                return end, rank[0], tuple(rank)
        return start, None, ()


def _generic_tokens(text: str, start: int, end: int) -> list[NormalizedToken]:
    if start >= end:
        return []
    chunk = text[start:end]
    cursor = start
    tokens: list[NormalizedToken] = []
    for word, flag in pseg.cut(chunk):
        if not word:
            continue
        found = text.find(word, cursor, end)
        if found < 0:
            found = cursor
            word = text[cursor : cursor + max(1, len(word))]
        if found > cursor:
            for offset, char in enumerate(text[cursor:found], start=cursor):
                tokens.append(NormalizedToken(char, char, "w" if char.isspace() else "x", offset, offset + 1, "fallback"))
        token_end = min(end, found + len(word))
        tokens.append(
            NormalizedToken(
                text[found:token_end],
                text[found:token_end],
                flag or "x",
                found,
                token_end,
                "word",
            )
        )
        cursor = token_end
    if cursor < end:
        for offset, char in enumerate(text[cursor:end], start=cursor):
            tokens.append(NormalizedToken(char, char, "w" if char.isspace() else "x", offset, offset + 1, "fallback"))
    return tokens


def normalize_text(text: str, matcher: TermMatcher) -> list[NormalizedToken]:
    """Normalize text while preserving exact, half-open character offsets."""
    tokens: list[NormalizedToken] = []
    cursor = 0
    generic_start = 0
    length = len(text)

    def flush_generic(until: int) -> None:
        nonlocal generic_start
        if generic_start < until:
            tokens.extend(_generic_tokens(text, generic_start, until))
        generic_start = until

    while cursor < length:
        quantity = _QUANTITY_RE.match(text, cursor)
        term_end, term, all_terms = matcher.match_at(text, cursor)
        special_end = cursor
        special_token: NormalizedToken | None = None
        if quantity:
            end = quantity.end()
            special_end = end
            special_token = NormalizedToken(
                text[cursor:end],
                text[cursor:end],
                "m",
                cursor,
                end,
                "quantity",
            )
        if term is not None and term_end >= special_end:
            special_end = term_end
            special_token = NormalizedToken(
                text[cursor:term_end],
                term.canonical,
                "nz" if term.kind in {"quality", "trait"} else "n",
                cursor,
                term_end,
                term.kind,
                tuple(item.canonical for item in all_terms),
            )
        if special_token is not None:
            flush_generic(cursor)
            tokens.append(special_token)
            cursor = special_end
            generic_start = special_end
        else:
            cursor += 1

    flush_generic(length)
    return tokens


def normalized_text(tokens: list[NormalizedToken], include_whitespace: bool = False) -> str:
    pieces = []
    for token in tokens:
        if not include_whitespace and token.source.isspace():
            continue
        pieces.append(token.normalized)
    return " ".join(pieces)


def normalize_application(application: dict[str, Any], matcher: TermMatcher) -> dict[str, Any]:
    tokens = normalize_text(application["text"], matcher)
    return {
        **application,
        "normalized_tokens": [token.as_dict(index) for index, token in enumerate(tokens)],
        "normalized_text": normalized_text(tokens),
    }
