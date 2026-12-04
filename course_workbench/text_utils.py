"""Normalisation, lightweight Chinese term extraction, and record helpers."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Iterable, List, Optional, Sequence, Set

from .taxonomy import ASCII_STOPWORDS, INTEREST_CONCEPTS, STOP_TERMS, all_interest_terms


_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_ASCII_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+#._-]*")

_LEXICON_TERMS = sorted(
    set(all_interest_terms()) | {term for term in STOP_TERMS if len(term) >= 2},
    key=lambda value: (-len(value), value.casefold()),
)


def normalize_text(value: object) -> str:
    """Normalise width, punctuation spacing, and case without dropping content."""

    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = text.replace("\u3000", " ")
    text = re.sub(r"[，、；：！？。,.!?;:（）()\[\]【】《》<>\"'“”‘’]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().casefold()


def display_text(value: object) -> str:
    """Normalise width but preserve the user's original case/punctuation."""

    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).replace("\u3000", " ")
    return re.sub(r"\s+", " ", text).strip()


def tokenize(text: object, extra_lexicon: Optional[Iterable[str]] = None) -> List[str]:
    """Return deterministic CJK/ASCII terms.

    The tokenizer combines known domain terms with CJK bigrams.  Bigrams make
    unseen descriptions still searchable while the stop-term filter keeps the
    index compact.
    """

    folded = normalize_text(text)
    if not folded:
        return []

    lexicon = _LEXICON_TERMS
    if extra_lexicon:
        merged = set(lexicon) | {normalize_text(item) for item in extra_lexicon if normalize_text(item)}
        lexicon = sorted(merged, key=lambda value: (-len(value), value))

    tokens: List[str] = []

    for match in _ASCII_TOKEN.finditer(folded):
        token = match.group(0).casefold()
        if len(token) >= 2 and token not in ASCII_STOPWORDS:
            tokens.append(token)

    for run_match in _CJK_RUN.finditer(folded):
        run = run_match.group(0)
        consumed = [False] * len(run)
        for term in lexicon:
            if not term or term.isascii() or len(term) < 2:
                continue
            start = 0
            while True:
                pos = run.find(term, start)
                if pos < 0:
                    break
                if any(consumed[pos:pos + len(term)]):
                    start = pos + 1
                    continue
                tokens.append(term)
                for index in range(pos, pos + len(term)):
                    consumed[index] = True
                start = pos + len(term)

        for index in range(len(run) - 1):
            if consumed[index] or consumed[index + 1]:
                continue
            bigram = run[index:index + 2]
            if is_noise_term(bigram):
                continue
            tokens.append(bigram)

    return sorted(tokens)


def is_noise_term(term: str) -> bool:
    if term in STOP_TERMS or term in ASCII_STOPWORDS:
        return True
    if len(term) < 2:
        return True
    if term.isdigit():
        return True
    return False


def extract_interest_concepts(text: object) -> List[dict]:
    """Return canonical interests plus the surface forms observed in text."""

    folded = normalize_text(text)
    results: List[dict] = []
    for canonical, forms in INTEREST_CONCEPTS.items():
        matched: List[str] = []
        for form in forms:
            if form.casefold().isascii():
                pattern = rf"(?<![a-z0-9]){re.escape(form.casefold())}(?![a-z0-9])"
                if re.search(pattern, folded):
                    matched.append(form)
            elif form.casefold() in folded:
                matched.append(form)
        if matched:
            results.append(
                {
                    "canonical": canonical,
                    "matched_terms": sorted(matched, key=lambda item: (-len(item), item)),
                    "expansion_terms": sorted(forms, key=lambda item: (-len(item), item.casefold())),
                }
            )
    results.sort(key=lambda item: item["canonical"])
    return results


def concept_expansion_terms(interests: Sequence[dict]) -> List[str]:
    terms: Set[str] = set()
    for interest in interests:
        terms.update(str(term) for term in interest.get("expansion_terms", []))
        terms.update(str(term) for term in interest.get("matched_terms", []))
    return sorted(terms, key=lambda item: (-len(item), item.casefold()))


def inverse_document_frequency(document_count: int, document_frequency: int) -> float:
    return math.log((document_count + 1) / (document_frequency + 1)) + 1.0


def round_score(value: float, places: int = 6) -> float:
    return round(float(value), places)


def unique_sorted(values: Iterable[str]) -> List[str]:
    return sorted({value for value in values if value})


def term_counts(values: Iterable[str]) -> Counter:
    return Counter(values)

