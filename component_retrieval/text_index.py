"""Metadata inverted index with character/bigram tokenisation and fuzzy tags."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from typing import Any, Iterable

from .models import Component


FIELD_WEIGHTS = {"name": 3.0, "tags": 2.4, "description": 1.2}
MODE_WEIGHTS = {"char": 0.40, "bigram": 0.70}
QUERY_STOPWORDS = {
    "的",
    "了",
    "一",
    "个",
    "带",
    "有",
    "和",
    "与",
    "以及",
    "需要",
    "想要",
    "找",
    "找一",
    "请",
    "一个",
    "一种",
    "排列",
    "样式",
}
ASCII_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
PUNCTUATION_RE = re.compile(
    r"[，。！？、；：,.!?;:'\"“”‘’（）()\[\]{}<>《》/\\|@#$%^&*+=~`·…—-]"
)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text)).lower()
    return PUNCTUATION_RE.sub("", text).strip()


def cjk_segments(text: str) -> list[str]:
    return CJK_RE.findall(normalize_text(text))


def ascii_words(text: str) -> list[str]:
    return ASCII_WORD_RE.findall(normalize_text(text))


def tokenize(text: str, mode: str) -> list[str]:
    """Tokenize Chinese text by unigrams (``char``) or adjacent bigrams."""
    if mode not in ("char", "bigram"):
        raise ValueError(f"unsupported tokenisation mode: {mode}")
    normalized = normalize_text(text)
    tokens: list[str] = []
    for segment in cjk_segments(normalized):
        if mode == "char":
            tokens.extend(character for character in segment)
        else:
            if len(segment) == 1:
                tokens.append(segment)
            else:
                tokens.extend(segment[index : index + 2] for index in range(len(segment) - 1))
    tokens.extend(ascii_words(normalized))
    return tokens


def query_tokens(text: str, mode: str) -> list[str]:
    return [
        token
        for token in tokenize(text, mode)
        if token not in QUERY_STOPWORDS and token.strip()
    ]


def _bigrams(value: str) -> set[str]:
    if len(value) <= 1:
        return {value} if value else set()
    return {value[index : index + 2] for index in range(len(value) - 1)}


def _fuzzy_segments(text: str) -> list[str]:
    """Short clauses are the only safe unit for typo-tolerant label matching."""
    raw_segments = re.split(r"[，。！？、；：,.!?;:\s/]+", text)
    segments = []
    for segment in raw_segments:
        normalized = normalize_text(segment)
        if normalized and len(normalized) <= 12:
            segments.append(normalized)
    return segments


def _best_window_similarity(label: str, query: str) -> float:
    """Best SequenceMatcher ratio of a label against similarly-sized query windows."""
    if not label or not query:
        return 0.0
    if label in query:
        return 1.0
    label_length = len(label)
    if abs(len(query) - label_length) <= 1:
        windows = [query]
    else:
        minimum = max(1, label_length - 1)
        maximum = min(len(query), label_length + 1)
        windows = []
        for size in range(minimum, maximum + 1):
            windows.extend(
                query[start : start + size]
                for start in range(0, len(query) - size + 1)
            )
    if not windows:
        return 0.0
    return max(SequenceMatcher(None, label, window).ratio() for window in windows)


class TextIndex:
    def __init__(self, components: Iterable[Component]) -> None:
        self.components = list(components)
        self.by_id = {component.component_id: component for component in self.components}
        self.postings: dict[str, dict[str, dict[str, list[tuple[str, float]]]]] = {
            "char": defaultdict(lambda: defaultdict(list)),
            "bigram": defaultdict(lambda: defaultdict(list)),
        }
        self.document_frequency: dict[str, defaultdict[str, int]] = {
            "char": defaultdict(int),
            "bigram": defaultdict(int),
        }
        self.vocabulary: dict[str, set[str]] = {"char": set(), "bigram": set()}
        self.labels: list[tuple[str, str]] = []
        self._build()

    def _build(self) -> None:
        for component in self.components:
            self.labels.append((component.name, "name"))
            self.labels.extend((tag, "tags") for tag in component.tags)
        self.labels = list(dict.fromkeys(self.labels))

        for mode in ("char", "bigram"):
            seen_per_doc: dict[str, set[str]] = defaultdict(set)
            for component in self.components:
                fields = {
                    "name": component.name,
                    "tags": " ".join(component.tags),
                    "description": component.description,
                }
                for field, value in fields.items():
                    counts = Counter(tokenize(value, mode))
                    length = sum(counts.values())
                    for token, frequency in counts.items():
                        tf = frequency / max(length, 1)
                        self.postings[mode][token][field].append(
                            (component.component_id, tf)
                        )
                        seen_per_doc[component.component_id].add(token)
                        self.vocabulary[mode].add(token)
            for doc_tokens in seen_per_doc.values():
                for token in doc_tokens:
                    self.document_frequency[mode][token] += 1

    def _idf(self, mode: str, token: str) -> float:
        df = self.document_frequency[mode].get(token, 0)
        return math.log((len(self.components) + 1) / (df + 1)) + 1.0

    def _lexical_mode_score(
        self, mode: str, text: str
    ) -> tuple[dict[str, float], list[str], list[str]]:
        tokens = query_tokens(text, mode)
        scores: defaultdict[str, float] = defaultdict(float)
        matched: list[str] = []
        unmatched: list[str] = []
        denominator = sum(self._idf(mode, token) for token in tokens) * max(
            FIELD_WEIGHTS.values()
        )
        for token in tokens:
            fields = self.postings[mode].get(token)
            if not fields:
                unmatched.append(token)
                continue
            matched.append(token)
            idf = self._idf(mode, token)
            for field, entries in fields.items():
                field_weight = FIELD_WEIGHTS[field]
                for component_id, tf in entries:
                    saturated_tf = tf / (tf + 0.35)
                    scores[component_id] += idf * field_weight * saturated_tf
        if denominator > 0:
            for component_id in scores:
                scores[component_id] = min(
                    1.0, scores[component_id] / denominator
                )
        return dict(scores), matched, unmatched

    def _approximate_tags(
        self, text: str
    ) -> tuple[dict[str, float], dict[str, list[dict[str, Any]]]]:
        normalized_query = normalize_text(text)
        if not normalized_query:
            return {}, {}
        present_labels = {
            normalize_text(label)
            for label, _ in self.labels
            if normalize_text(label) in normalized_query
        }
        segments = [
            segment
            for segment in _fuzzy_segments(text)
            if not any(present in segment for present in present_labels)
        ]
        if not segments:
            return {}, {}
        scores: defaultdict[str, float] = defaultdict(float)
        matches: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        for component in self.components:
            best_similarity = 0.0
            best_label = ""
            best_field = ""
            for label, field in [
                (component.name, "name"),
                *((tag, "tags") for tag in component.tags),
            ]:
                normalized_label = normalize_text(label)
                if not normalized_label:
                    continue
                if normalized_label in present_labels:
                    continue
                if any(
                    SequenceMatcher(None, normalized_label, present).ratio() >= 0.74
                    for present in present_labels
                ):
                    continue
                similarity = max(
                    _best_window_similarity(normalized_label, segment)
                    for segment in segments
                )
                if similarity > best_similarity:
                    best_similarity = similarity
                    best_label = label
                    best_field = field
            if 0.50 <= best_similarity < 0.995:
                field_weight = FIELD_WEIGHTS.get(best_field, 1.0)
                fuzzy_score = min(0.55, best_similarity * field_weight / 5.2)
                scores[component.component_id] = fuzzy_score
                matches[component.component_id].append(
                    {
                        "label": best_label,
                        "field": best_field,
                        "similarity": round(best_similarity, 4),
                        "source": "unknown_query_term_fuzzy_tag",
                    }
                )
        return dict(scores), dict(matches)

    def search(self, text: str, limit: int) -> dict[str, Any]:
        char_scores, char_matched, char_unmatched = self._lexical_mode_score(
            "char", text
        )
        bigram_scores, bigram_matched, bigram_unmatched = self._lexical_mode_score(
            "bigram", text
        )
        approximate_scores, approximate_matches = self._approximate_tags(text)
        combined_scores: defaultdict[str, float] = defaultdict(float)
        for component_id in set(char_scores) | set(bigram_scores) | set(
            approximate_scores
        ):
            combined_scores[component_id] = min(
                1.0,
                MODE_WEIGHTS["char"] * char_scores.get(component_id, 0.0)
                + MODE_WEIGHTS["bigram"] * bigram_scores.get(component_id, 0.0)
                + approximate_scores.get(component_id, 0.0),
            )

        ranked = sorted(
            combined_scores.items(), key=lambda pair: (-pair[1], pair[0])
        )[:limit]
        hits = []
        for rank, (component_id, score) in enumerate(ranked, start=1):
            hits.append(
                {
                    "component_id": component_id,
                    "score": round(float(score), 6),
                    "evidence": {
                        "char_score": round(char_scores.get(component_id, 0.0), 6),
                        "bigram_score": round(
                            bigram_scores.get(component_id, 0.0), 6
                        ),
                        "approximate_score": round(
                            approximate_scores.get(component_id, 0.0), 6
                        ),
                        "approximate_labels": approximate_matches.get(
                            component_id, []
                        ),
                        "matched_fields": self._matched_fields(
                            component_id, char_matched + bigram_matched
                        ),
                    },
                }
            )
        return {
            "hits": hits,
            "mode_stats": {
                "char": {
                    "query_tokens": query_tokens(text, "char"),
                    "matched_query_tokens": char_matched,
                    "unmatched_query_tokens": char_unmatched,
                    "candidate_count": len(char_scores),
                    "recall_characteristic": (
                        "按字切分召回更宽，能覆盖命名差异与部分错字；"
                        "但常见单字会带来更多弱相关候选"
                    ),
                },
                "bigram": {
                    "query_tokens": query_tokens(text, "bigram"),
                    "matched_query_tokens": bigram_matched,
                    "unmatched_query_tokens": bigram_unmatched,
                    "candidate_count": len(bigram_scores),
                    "recall_characteristic": (
                        "按二元组切分精确性更高，能突出连续短语；"
                        "错位或未登录词会漏召回，因此与按字路径融合"
                    ),
                },
            },
            "unknown_query_terms": sorted(
                set(char_unmatched) | set(bigram_unmatched)
            ),
            "fuzzy_label_match_count": len(approximate_matches),
            "combined_mode_weights": MODE_WEIGHTS,
        }

    def _matched_fields(
        self, component_id: str, matched_tokens: list[str]
    ) -> list[str]:
        fields: set[str] = set()
        for token in set(matched_tokens):
            for mode in ("char", "bigram"):
                token_fields = self.postings[mode].get(token, {})
                for field, entries in token_fields.items():
                    if any(entry_id == component_id for entry_id, _ in entries):
                        fields.add(field)
        return sorted(fields)
