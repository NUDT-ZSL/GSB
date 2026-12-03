"""Explicit phrase extraction and canonical topic matching.

Resource tags are compared by canonical identity, never by raw substring
containment. Query aliases are phrase matches; one-character CJK aliases are
rejected by :mod:`med_explore.config` to prevent accidental matches.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Mapping


def normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"\s+", " ", normalized)


def _has_ascii_word_char(value: str) -> bool:
    return any(("a" <= char <= "z") or ("0" <= char <= "9") for char in value)


def _is_single_cjk(value: str) -> bool:
    compact = "".join(value.split())
    return len(compact) == 1 and any("\u3400" <= char <= "\u9fff" for char in compact)


def _alias_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias)
    if _has_ascii_word_char(alias):
        return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])")
    return re.compile(escaped)


@dataclass(frozen=True)
class TopicMention:
    kind: str
    canonical: str
    alias: str
    start: int
    end: int


class TopicLexicon:
    def __init__(
        self,
        body_parts: Mapping[str, Iterable[str]],
        signs: Mapping[str, Iterable[str]],
    ) -> None:
        self.body_aliases = self._build_aliases(body_parts)
        self.sign_aliases = self._build_aliases(signs)
        self.body_canonicals = {normalize_text(item) for item in body_parts}
        self.sign_canonicals = {normalize_text(item) for item in signs}
        self._body_patterns = self._query_patterns(self.body_aliases)
        self._sign_patterns = self._query_patterns(self.sign_aliases)

    @staticmethod
    def _build_aliases(
        topics: Mapping[str, Iterable[str]],
    ) -> dict[str, str]:
        result: dict[str, str] = {}
        for canonical, aliases in topics.items():
            canonical_norm = normalize_text(canonical)
            result[canonical_norm] = canonical_norm
            for alias in aliases:
                alias_norm = normalize_text(alias)
                if alias_norm:
                    result[alias_norm] = canonical_norm
        return result

    @staticmethod
    def _query_patterns(aliases: Mapping[str, str]) -> list[tuple]:
        # Canonical one-character CJK names remain valid resource tags, but
        # are not searchable phrases on their own. This prevents 肺 from
        # matching every word containing 肺 while aliases such as 肺部 work.
        return [
            (alias, canonical, _alias_pattern(alias))
            for alias, canonical in aliases.items()
            if not _is_single_cjk(alias)
        ]

    def canonical_body(self, tag: str) -> str:
        normalized = normalize_text(tag)
        return self.body_aliases.get(normalized, normalized)

    def canonical_sign(self, tag: str) -> str:
        normalized = normalize_text(tag)
        return self.sign_aliases.get(normalized, normalized)

    def _mentions(self, text: str, patterns: list[tuple]) -> list[TopicMention]:
        hits: list[TopicMention] = []
        for alias, canonical, pattern in patterns:
            for match in pattern.finditer(text):
                hits.append(
                    TopicMention(
                        kind="topic",
                        canonical=canonical,
                        alias=alias,
                        start=match.start(),
                        end=match.end(),
                    )
                )
        # Longest phrase wins. This makes 肺部 win over a hypothetical 肺 alias
        # and prevents overlapping fragments from being counted as two topics.
        hits.sort(key=lambda item: (-(item.end - item.start), item.start, item.canonical))
        occupied: list[tuple[int, int]] = []
        accepted: list[TopicMention] = []
        for hit in hits:
            if any(hit.start < end and hit.end > start for start, end in occupied):
                continue
            occupied.append((hit.start, hit.end))
            accepted.append(hit)
        accepted.sort(key=lambda item: (item.start, item.end, item.canonical))
        return accepted

    def extract(self, text: str) -> tuple[list[str], list[str], list[dict]]:
        normalized = normalize_text(text)
        body_hits = self._mentions(normalized, self._body_patterns)
        sign_hits = self._mentions(normalized, self._sign_patterns)

        body_parts: list[str] = []
        signs: list[str] = []
        for hit in body_hits:
            if hit.canonical not in body_parts:
                body_parts.append(hit.canonical)
        for hit in sign_hits:
            if hit.canonical not in signs:
                signs.append(hit.canonical)

        mentions = [
            {
                "kind": "body",
                "topic": hit.canonical,
                "alias": hit.alias,
                "span": [hit.start, hit.end],
            }
            for hit in body_hits
        ] + [
            {
                "kind": "sign",
                "topic": hit.canonical,
                "alias": hit.alias,
                "span": [hit.start, hit.end],
            }
            for hit in sign_hits
        ]
        mentions.sort(key=lambda item: (item["span"][0], item["kind"], item["topic"]))
        return body_parts, signs, mentions

    def canonical_sign_list(self, tags: Iterable[str]) -> list[str]:
        result: list[str] = []
        for tag in tags:
            canonical = self.canonical_sign(tag)
            if canonical not in result:
                result.append(canonical)
        return result
