"""Split drafts into atomic statements and bind explicit citation markers."""

from __future__ import annotations

import re

from .text_utils import CITATION_RE, citation_ids_from_match, normalize_text


DELIMITERS = {
    "。": "period",
    "；": "semicolon",
    ";": "semicolon",
    "！": "exclamation",
    "!": "exclamation",
    "？": "question",
    "?": "question",
    "\n": "newline",
}

SPLIT_BASIS_TEXT = {
    "period": "句号",
    "semicolon": "分号",
    "exclamation": "感叹号",
    "question": "问号",
    "newline": "换行",
    "citation": "显式引用标记",
}


def _ascii_period_is_boundary(text: str, index: int) -> bool:
    if text[index] != ".":
        return False
    previous_is_digit = index > 0 and text[index - 1].isdigit()
    next_is_digit = index + 1 < len(text) and text[index + 1].isdigit()
    return not (previous_is_digit and next_is_digit)


def _scan_tokens(answer: str) -> list[dict]:
    text = normalize_text(answer)
    tokens: list[dict] = []
    text_start = 0
    index = 0

    def flush_text(end: int) -> None:
        if end > text_start:
            tokens.append({"type": "text", "value": text[text_start:end]})

    while index < len(text):
        citation_match = CITATION_RE.match(text, index)
        if citation_match:
            flush_text(index)
            tokens.append(
                {
                    "type": "citation",
                    "ids": citation_ids_from_match(citation_match),
                    "marker": citation_match.group(0),
                }
            )
            index = citation_match.end()
            text_start = index
            continue

        char = text[index]
        is_delimiter = char in DELIMITERS or _ascii_period_is_boundary(text, index)
        if is_delimiter:
            flush_text(index)
            code = DELIMITERS.get(char, "period")
            tokens.append(
                {
                    "type": "delimiter",
                    "value": char,
                    "basis": code,
                }
            )
            index += 1
            text_start = index
            continue

        index += 1

    flush_text(len(text))
    return tokens


def extract_all_citation_ids(answer: str) -> list[str]:
    ids: list[str] = []
    for match in CITATION_RE.finditer(normalize_text(answer)):
        for citation_id in citation_ids_from_match(match):
            if citation_id not in ids:
                ids.append(citation_id)
    return ids


def split_atomic_statements(answer: str) -> list[dict]:
    """Return statement IDs, text, citations, and split rationale.

    A citation marker is both an attachment point and a boundary. This handles
    common generated output such as ``结论[F1]；另一条结论[F2]。`` without
    letting F2 attach to the first statement.
    """

    tokens = _scan_tokens(answer)
    atoms: list[dict] = []
    text_parts: list[str] = []
    raw_parts: list[str] = []
    citation_ids: list[str] = []
    citation_markers: list[str] = []
    split_basis: list[str] = []
    pending_boundary = False

    def add_basis(basis: str) -> None:
        if basis not in split_basis:
            split_basis.append(basis)

    def flush() -> None:
        nonlocal text_parts, raw_parts, citation_ids, citation_markers, split_basis
        statement_text = "".join(text_parts).strip()
        raw_text = "".join(raw_parts).strip()
        if statement_text:
            statement_number = len(atoms) + 1
            atoms.append(
                {
                    "statement_id": f"S{statement_number}",
                    "text": statement_text,
                    "raw_text": raw_text,
                    "citation_ids": list(dict.fromkeys(citation_ids)),
                    "citation_markers": list(citation_markers),
                    "has_citation": bool(citation_ids),
                    "split_basis": list(split_basis),
                    "split_basis_text": [
                        (
                            "显式引用标记["
                            + basis.split(":", 1)[1].replace(",", "、")
                            + "]"
                            if basis.startswith("citation:")
                            else SPLIT_BASIS_TEXT.get(basis, basis)
                        )
                        for basis in split_basis
                    ],
                }
            )
        text_parts = []
        raw_parts = []
        citation_ids = []
        citation_markers = []
        split_basis = []

    for token in tokens:
        if token["type"] == "text":
            value = token["value"]
            if pending_boundary and value.strip():
                flush()
                pending_boundary = False
            text_parts.append(value)
            raw_parts.append(value)
            continue

        if token["type"] == "delimiter":
            value = token["value"]
            text_parts.append(value)
            raw_parts.append(value)
            add_basis(token["basis"])
            pending_boundary = True
            continue

        if token["type"] == "citation":
            for citation_id in token["ids"]:
                if citation_id not in citation_ids:
                    citation_ids.append(citation_id)
            citation_markers.append(token["marker"])
            raw_parts.append(token["marker"])
            add_basis("citation:" + ",".join(token["ids"]))
            # Do not flush yet: consecutive citation markers belong to the same
            # statement. The next text token starts a new statement.
            pending_boundary = True

    flush()
    return atoms


def statement_text_without_citations(statement: dict) -> str:
    return CITATION_RE.sub("", statement.get("raw_text", statement.get("text", ""))).strip()


def statement_raw_with_citations(statement: dict) -> str:
    return statement.get("raw_text", "").strip()


def parse_citation_marker(marker: str) -> list[str]:
    match = CITATION_RE.match(marker)
    return citation_ids_from_match(match) if match else []


def is_citation_only(text: str) -> bool:
    return bool(CITATION_RE.fullmatch(normalize_text(text)))


def delimiter_counts(answer: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for token in _scan_tokens(answer):
        if token["type"] == "delimiter":
            counts[token["basis"]] = counts.get(token["basis"], 0) + 1
    return counts


LINE_BREAK_RE = re.compile(r"\r\n?")

