"""Text normalization and deterministic identifiers."""

from __future__ import annotations

import hashlib
import re
import unicodedata


_SEPARATORS = re.compile(r"[^\w]+", flags=re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize_query(value: str) -> str:
    """Normalize a query while preserving CJK ideographs.

    NFKC folds compatibility forms, casefold handles Latin scripts, and all
    punctuation/whitespace variants collapse to single spaces.  The result is
    stable across reloads and can be used as part of a query-family key.
    """

    folded = unicodedata.normalize("NFKC", str(value)).casefold()
    folded = _SEPARATORS.sub(" ", folded)
    return _SPACES.sub(" ", folded).strip()


def family_key(source_lang: str, target_lang: str, normalized_query: str) -> str:
    material = f"{source_lang.strip().lower()}|{target_lang.strip().lower()}|{normalized_query}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    return f"qf_{digest}"


def stable_id(*parts: object, prefix: str = "id") -> str:
    material = "\x1f".join(str(part) for part in parts)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}_{digest}"


def tokenize(value: str) -> set[str]:
    normalized = normalize_query(value)
    if not normalized:
        return set()
    # CJK phrases are not segmented in this offline workbench; character
    # bigrams provide a useful, language-neutral overlap signal.
    tokens: set[str] = set(normalized.split())
    compact = normalized.replace(" ", "")
    if any("\u3400" <= char <= "\u9fff" for char in compact):
        tokens.update(compact[index : index + 2] for index in range(max(0, len(compact) - 1)))
    return {token for token in tokens if token}


def overlap_ratio(query_tokens: set[str], text: str) -> float:
    if not query_tokens:
        return 0.0
    document_tokens = tokenize(text)
    return len(query_tokens & document_tokens) / len(query_tokens)
