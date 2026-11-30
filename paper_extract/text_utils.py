"""Caption, label, and text normalization helpers."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher


FIGURE_RE = re.compile(r"(?i)\b(?:figure|fig\.?)\s*([A-Z]?\d+(?:[.\-]\d+)?)")
TABLE_RE = re.compile(r"(?i)\b(?:table|tab\.?)\s*([A-Z]?\d+(?:[.\-]\d+)?)")
FIGURE_CN_RE = re.compile(r"(?:图|圖)\s*([A-Z]?\d+(?:[.\-]\d+)?)")
TABLE_CN_RE = re.compile(r"表\s*([A-Z]?\d+(?:[.\-]\d+)?)")
CONTINUED_RE = re.compile(r"(?i)\b(?:continued|cont\.?|continued from)\b|续|續|接上页|接上頁")
NUMBER_RE = re.compile(r"^[<>≤≥~≈+\-−]?\s*\d+(?:[.,]\d+)?\s*(?:%|ms|s|m|k|M|GB|MB)?$")
ANY_NUMBER_RE = re.compile(r"[<>≤≥~≈+\-−]?\d+(?:[.,]\d+)?")


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").lower()
    value = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def normalize_label(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").strip()
    value = value.replace("−", "-").replace("–", "-").replace("—", "-")
    return value.strip(" .:()[]{}")


def caption_kind(text: str) -> str | None:
    if FIGURE_RE.search(text) or FIGURE_CN_RE.search(text):
        return "figure"
    if TABLE_RE.search(text) or TABLE_CN_RE.search(text):
        return "table"
    return None


def caption_label(text: str, kind: str | None = None) -> str | None:
    if kind == "figure":
        match = FIGURE_RE.search(text) or FIGURE_CN_RE.search(text)
    elif kind == "table":
        match = TABLE_RE.search(text) or TABLE_CN_RE.search(text)
    else:
        match = FIGURE_RE.search(text) or FIGURE_CN_RE.search(text) or TABLE_RE.search(text) or TABLE_CN_RE.search(text)
    return normalize_label(match.group(1)) if match else None


def is_continued(text: str) -> bool:
    return bool(CONTINUED_RE.search(text or ""))


def text_similarity(left: str, right: str) -> float:
    left_norm = normalize_text(left)
    right_norm = normalize_text(right)
    if not left_norm and not right_norm:
        return 1.0
    if not left_norm or not right_norm:
        return 0.0
    if left_norm == right_norm:
        return 1.0
    sequence = SequenceMatcher(None, left_norm, right_norm).ratio()
    left_tokens, right_tokens = set(left_norm.split()), set(right_norm.split())
    jaccard = len(left_tokens & right_tokens) / len(left_tokens | right_tokens) if left_tokens | right_tokens else 0.0
    containment = 1.0 if left_norm in right_norm or right_norm in left_norm else 0.0
    return max(sequence, jaccard, containment)


def is_numeric_text(value: str) -> bool:
    return bool(NUMBER_RE.match((value or "").strip()))


def contains_number(value: str) -> bool:
    return bool(ANY_NUMBER_RE.search(value or ""))

