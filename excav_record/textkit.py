"""Text normalization, character-level similarity and sentence splitting."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

_PUNCT_RE = re.compile(
    r"[\s，。、；：！？,.;:!?()（）“”\"‘’《》—\-~·…\[\]【】]+"
)

_SENT_SPLIT_RE = re.compile(r"(?<=[。！？])")


def normalize_text(text: str) -> str:
    """Remove whitespace and punctuation for similarity comparison."""
    if not text:
        return ""
    return _PUNCT_RE.sub("", text)


def split_sentences(text: str) -> list[str]:
    """Split display text on Chinese/ASCII sentence terminators.

    Returns non-empty sentence strings that retain their terminator.
    """
    if not text:
        return []
    parts = [p.strip() for p in _SENT_SPLIT_RE.split(text) if p and p.strip()]
    if not parts:
        return [text.strip()]
    # Any trailing fragment without a terminator becomes its own sentence.
    return parts


def char_similarity(a: str, b: str) -> float:
    """Character-level SequenceMatcher ratio on normalized strings.

    Operates on individual characters (not word tokens), which is the required
    metric for Chinese field notes where words are not whitespace-delimited.
    """
    na, nb = normalize_text(a), normalize_text(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    return float(SequenceMatcher(None, na, nb, autojunk=False).ratio())


def lcs_char_ratio(a: str, b: str) -> float:
    """Independent longest-common-subsequence char ratio.

    Used by the reference implementation so that repeat detection does not
    share the pipeline's SequenceMatcher code path.
    """
    na, nb = normalize_text(a), normalize_text(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    prev = [0] * (len(nb) + 1)
    for ca in na:
        cur = [0] * (len(nb) + 1)
        for j, cb in enumerate(nb, start=1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
            else:
                cur[j] = max(prev[j], cur[j - 1])
        prev = cur
    lcs = prev[-1]
    return float(2.0 * lcs / (len(na) + len(nb)))


def format_clock(sample: int | float, sample_rate: int) -> str:
    """Format a sample position as HH:MM:SS.mmm."""
    ms = int(round(float(sample) * 1000.0 / sample_rate))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def ms_to_clock(ms: int) -> str:
    hours, rem = divmod(int(ms), 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"
