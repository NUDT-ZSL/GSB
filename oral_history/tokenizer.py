"""Filler removal, fixed sub-word segmentation and deterministic vocabulary."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from typing import Any, Iterable


PAD_TOKEN = "[PAD]"
UNK_TOKEN = "[UNK]"
CLS_TOKEN = "[CLS]"
SEP_TOKEN = "[SEP]"
TRUNC_TOKEN = "[TRUNC]"
SPECIAL_TOKENS = [PAD_TOKEN, UNK_TOKEN, CLS_TOKEN, SEP_TOKEN, TRUNC_TOKEN]

FILLER_PHRASES = [
    "你晓得吧", "怎么说呢", "就是说", "后来呢", "其实吧", "这么着",
    "然后", "反正", "那个", "嗯", "呃", "啊", "唉", "哟", "是吧",
]
FILLER_RE = re.compile("|".join(re.escape(item) for item in sorted(FILLER_PHRASES, key=len, reverse=True)))
TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u3400-\u9fff]|[^\sA-Za-z0-9\u3400-\u9fff]")


def remove_fillers(text: str) -> str:
    """Normalize transcripts and remove fixed spoken-language fillers."""

    normalized = unicodedata.normalize("NFKC", text)
    normalized = FILLER_RE.sub("", normalized)
    normalized = re.sub(r"[，,]{2,}", "，", normalized)
    normalized = re.sub(r"[。！？；]{2,}", "。", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def segment(text: str) -> list[str]:
    """Fixed character/word sub-word rule suitable for unsegmented Chinese."""

    return TOKEN_RE.findall(remove_fillers(text))


def tokenize_text(text: str) -> list[str]:
    return segment(text)


def build_vocabulary(
    texts: Iterable[str],
    min_frequency: int = 1,
) -> list[str]:
    """Sort by descending count then lexical order for byte stability."""

    counts: Counter[str] = Counter()
    for text in texts:
        counts.update(segment(text))
    candidates = [
        (token, count)
        for token, count in counts.items()
        if count >= min_frequency and token not in SPECIAL_TOKENS
    ]
    candidates.sort(key=lambda item: (-item[1], item[0]))
    return SPECIAL_TOKENS + [token for token, _ in candidates]


def vocab_fingerprint(vocab: list[str]) -> str:
    payload = "\n".join(vocab).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def encode_and_pad(
    text: str,
    vocab: list[str],
    max_length: int,
) -> dict[str, Any]:
    """Encode with special tokens and record any explicit truncation."""

    if max_length < 3:
        raise ValueError("max_length must leave room for [CLS], content and marker")
    token_to_id = {token: index for index, token in enumerate(vocab)}
    units = segment(text)
    available = max_length - 2  # [CLS] + one closing marker
    if len(units) > available:
        kept = units[:available]
        closing = TRUNC_TOKEN
        truncated = True
        dropped = len(units) - available
    else:
        kept = units
        closing = SEP_TOKEN
        truncated = False
        dropped = 0
    sequence = [CLS_TOKEN] + kept + [closing]
    ids = [token_to_id.get(token, token_to_id[UNK_TOKEN]) for token in sequence]
    ids.extend([token_to_id[PAD_TOKEN]] * (max_length - len(ids)))
    return {
        "tokens": sequence,
        "token_ids": ids,
        "token_count": len(sequence),
        "truncated": truncated,
        "dropped_token_count": dropped,
        "truncation_marker": TRUNC_TOKEN if truncated else None,
        "filler_removed_text": remove_fillers(text),
    }


def token_records(
    paragraphs: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    texts_for_vocab: list[str],
    max_length: int,
    min_frequency: int,
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]], str]:
    """Tokenize both paragraph and catalogue sides against one vocabulary."""

    vocab = build_vocabulary(texts_for_vocab, min_frequency=min_frequency)
    paragraph_rows: list[dict[str, Any]] = []
    entry_rows: list[dict[str, Any]] = []
    for paragraph in paragraphs:
        encoded = encode_and_pad(paragraph["text"], vocab, max_length)
        encoded.update(
            {
                "paragraph_id": paragraph["paragraph_id"],
                "split": paragraph["split"],
                "related_entry_ids": paragraph["related_entry_ids"],
                "primary_entry_id": paragraph["primary_entry_id"],
                "generator_pseudo_negative_entry_ids": paragraph[
                    "generator_pseudo_negative_entry_ids"
                ],
            }
        )
        paragraph_rows.append(encoded)
    for entry in entries:
        encoded = encode_and_pad(entry["text"], vocab, max_length)
        encoded.update(
            {
                "entry_id": entry["entry_id"],
                "entry_type": entry["entry_type"],
                "person_id": entry["person_id"],
                "place_id": entry["place_id"],
                "event_id": entry["event_id"],
                "generator_pseudo_negative": bool(entry.get("generator_pseudo_negative", False)),
            }
        )
        entry_rows.append(encoded)
    return vocab, paragraph_rows, entry_rows, vocab_fingerprint(vocab)

