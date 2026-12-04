"""Fixed braille vocabulary and deterministic three-domain rewrite rules.

The token universe is shared by every adapter and by the student.  Source
sequences are plain-text token streams; target sequences are the rule-specific
braille transcription token streams used as next-token hard labels.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Fixed vocabulary (order is part of the deterministic on-disk format)
# ---------------------------------------------------------------------------
PAD = "<PAD>"

LETTERS = [f"L{i}" for i in range(10)]  # L0 .. L9, letter-like plain tokens
DIGITS = [f"D{i}" for i in range(10)]  # D0 .. D9
SYMBOLS = ["+", "-", "*", "/", "="]
STRUCTURAL = ["SP", "LPAREN", "RPAREN", "NB"]

# Target-only braille markers (never appear in a source stream).
TARGET_MARKERS = [
    "NUM",  # number indicator (current/pinyin/science digit runs)
    "CTR",  # double-spelling contraction marker (pinyin only)
    "SEG_S",  # opening segment symbol (science)
    "SEG_E",  # closing segment symbol (science)
    "FRA",  # fraction segment symbol (science)
]

TOKENS = [PAD] + LETTERS + DIGITS + SYMBOLS + STRUCTURAL + TARGET_MARKERS
TOKEN_TO_ID = {token: index for index, token in enumerate(TOKENS)}
VOCAB_SIZE = len(TOKENS)

ID_TO_TOKEN = {index: token for token, index in TOKEN_TO_ID.items()}

# Domain identifiers and their human-readable names.
DOMAINS = ("current", "pinyin", "science")
DOMAIN_NAMES = {
    "current": "现行盲文",
    "pinyin": "双拼缩略盲文",
    "science": "数理化记法",
}

# Segment symbols per domain (positions that count toward segment accuracy).
SEGMENT_TOKENS = {
    "current": ("NUM",),
    "pinyin": ("CTR", "NUM"),
    "science": ("SEG_S", "SEG_E", "FRA", "NUM"),
}
SEGMENT_IDS = {
    domain: {TOKEN_TO_ID[token] for token in tokens}
    for domain, tokens in SEGMENT_TOKENS.items()
}

# Word boundary token.  ``NB`` is the explicit non-boundary marker produced by
# contraction / notation rules when a plain ``SP`` boundary is absorbed.
BOUNDARY_TOKEN = "SP"
NON_BOUNDARY_TOKEN = "NB"
BOUNDARY_ID = TOKEN_TO_ID[BOUNDARY_TOKEN]
NON_BOUNDARY_ID = TOKEN_TO_ID[NON_BOUNDARY_TOKEN]


def token_id(token: str) -> int:
    """Return the vocabulary id of ``token``."""
    return TOKEN_TO_ID[token]


def id_token(index: int) -> str:
    """Return the token text of vocabulary id ``index``."""
    return ID_TO_TOKEN[index]


def _is_digit(token: str) -> bool:
    return token in TOKEN_TO_ID and token.startswith("D")


def _is_letter(token: str) -> bool:
    return token in TOKEN_TO_ID and token.startswith("L")


def _digit_run_start(seq: list[str], pos: int) -> bool:
    """True when ``pos`` is the first token of a maximal digit run."""
    if not _is_digit(seq[pos]):
        return False
    if pos == 0:
        return True
    previous = seq[pos - 1]
    return not _is_digit(previous)


def transform(source: list[str], domain: str) -> list[str]:
    """Apply a fixed, deterministic braille rule to ``source``.

    Rules are deliberately local so that a small context window can represent
    them, while still exhibiting the interference described in the task:
    contraction markers and segment symbols are domain specific.

    Args:
        source: Plain-text token sequence using source-visible tokens.
        domain: One of :data:`DOMAINS`.

    Returns:
        A target braille token sequence of the same length as ``source``.
    """
    if domain not in DOMAINS:
        raise ValueError(f"unknown domain {domain!r}; expected one of {DOMAINS}")

    target: list[str] = []
    length = len(source)
    for pos, token in enumerate(source):
        # Number indicator: every domain prefixes a digit run with NUM, but
        # the NUM slot replaces the first digit token in this aligned setup.
        if _digit_run_start(source, pos):
            target.append("NUM")
            continue

        if domain == "current":
            target.append(token)
            continue

        if domain == "pinyin":
            # Backward-only contraction rule so it is learnable from the
            # fixed history window: an SP immediately following an adjacent
            # letter pair becomes the contraction marker CTR and absorbs the
            # word boundary.  Other SP tokens remain ordinary boundaries.
            if token == "SP" and pos >= 2 and _is_letter(source[pos - 1]) and _is_letter(
                source[pos - 2]
            ):
                target.append("CTR")
            else:
                target.append(token)
            continue

        # science domain
        if token == "LPAREN":
            target.append("SEG_S")
        elif token == "RPAREN":
            target.append("SEG_E")
        elif token == "/":
            # A fraction slash between operands becomes a fraction segment.
            target.append("FRA")
        elif token == "SP":
            # Backward-only rule: notation absorbs a boundary immediately
            # following an operator or structural symbol.  Using only the
            # previous token keeps the rule learnable from the history window.
            previous = source[pos - 1] if pos > 0 else ""
            if previous in {"LPAREN", "RPAREN", "/", "+", "-", "*", "="}:
                target.append("NB")
            else:
                target.append("SP")
        else:
            target.append(token)

    if len(target) != len(source):
        raise AssertionError("rule transform must preserve aligned sequence length")
    return target


def encode(tokens: list[str]) -> list[int]:
    """Encode a token sequence to vocabulary ids."""
    return [TOKEN_TO_ID[token] for token in tokens]


def decode(ids: list[int]) -> list[str]:
    """Decode vocabulary ids back to token strings."""
    return [ID_TO_TOKEN[int(index)] for index in ids]
