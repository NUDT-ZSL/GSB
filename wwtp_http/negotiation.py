from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable

from .config import SUPPORTED_ENCODINGS, SUPPORTED_MEDIA_TYPES

_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_QVALUE_RE = re.compile(r"^(?:0(?:\.\d{0,3})?|1(?:\.0{0,3})?)$")


class HeaderParseError(ValueError):
    """Raised when a negotiation header is syntactically invalid."""


def split_http_list(value: str, delimiter: str = ",") -> list[str]:
    """Split a comma/semicolon separated header while preserving quoted text."""
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    escaped = False

    for char in value:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if quoted and char == "\\":
            current.append(char)
            escaped = True
            continue
        if char == '"':
            quoted = not quoted
            current.append(char)
            continue
        if char == delimiter and not quoted:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)

    if quoted:
        raise HeaderParseError("unterminated quoted string")
    parts.append("".join(current).strip())
    return parts


def parse_qvalue(value: str) -> float:
    value = value.strip()
    if not _QVALUE_RE.fullmatch(value):
        raise HeaderParseError(f"invalid q value: {value!r}")
    return float(value)


def _parse_parameters(item: str) -> tuple[str, dict[str, str], float]:
    pieces = split_http_list(item, ";")
    main = pieces[0].strip()
    parameters: dict[str, str] = {}
    q = 1.0

    for parameter in pieces[1:]:
        if not parameter:
            continue
        name, separator, value = parameter.partition("=")
        name = name.strip().lower()
        if not separator or not name:
            raise HeaderParseError(f"invalid parameter: {parameter!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        if name in parameters:
            raise HeaderParseError(f"duplicate parameter: {name}")
        parameters[name] = value

    if "q" in parameters:
        q = parse_qvalue(parameters["q"])
    return main, parameters, q


@dataclass(frozen=True)
class MediaRange:
    raw: str
    media_type: str
    subtype: str
    q: float
    index: int

    @property
    def is_wildcard(self) -> bool:
        return self.media_type == "*" or self.subtype == "*"

    @property
    def specificity(self) -> int:
        if self.media_type == "*" and self.subtype == "*":
            return 0
        if self.subtype == "*":
            return 1
        return 2


@dataclass(frozen=True)
class MediaCandidate:
    media_type: str
    q: float
    source: str
    matched: str | None
    specificity: int
    client_index: int
    wildcard_hit: bool

    @property
    def acceptable(self) -> bool:
        return self.q > 0.0

    def to_dict(self) -> dict[str, object]:
        client_index: int | None = (
            None if math.isinf(self.client_index) else self.client_index
        )
        return {
            "media_type": self.media_type,
            "q": self.q,
            "acceptable": self.acceptable,
            "source": self.source,
            "matched_range": self.matched,
            "specificity": self.specificity,
            "client_index": client_index,
            "wildcard_hit": self.wildcard_hit,
        }


@dataclass(frozen=True)
class EncodingCandidate:
    content_encoding: str
    q: float
    source: str
    matched: str | None
    specificity: int
    client_index: int
    wildcard_hit: bool
    explicit: bool

    @property
    def acceptable(self) -> bool:
        return self.q > 0.0

    def to_dict(self) -> dict[str, object]:
        client_index: int | None = (
            None if math.isinf(self.client_index) else self.client_index
        )
        return {
            "content_encoding": self.content_encoding,
            "q": self.q,
            "acceptable": self.acceptable,
            "source": self.source,
            "matched_range": self.matched,
            "specificity": self.specificity,
            "client_index": client_index,
            "wildcard_hit": self.wildcard_hit,
            "explicit": self.explicit,
        }


@dataclass(frozen=True)
class RepresentationCandidate:
    media_type: str
    content_encoding: str
    q: float
    media_q: float
    encoding_q: float
    media_source: str
    encoding_source: str
    media_specificity: int
    encoding_specificity: int
    media_index: int
    encoding_index: int
    server_index: int

    def to_dict(self) -> dict[str, object]:
        return {
            "media_type": self.media_type,
            "content_encoding": self.content_encoding,
            "q": self.q,
            "media_q": self.media_q,
            "encoding_q": self.encoding_q,
            "q_formula": "media_q * encoding_q",
            "media_q_source": self.media_source,
            "encoding_q_source": self.encoding_source,
            "media_specificity": self.media_specificity,
            "encoding_specificity": self.encoding_specificity,
        }


@dataclass
class NegotiationResult:
    accept_raw: str | None
    accept_encoding_raw: str | None
    media_candidates: list[MediaCandidate]
    encoding_candidates: list[EncodingCandidate]
    representation_candidates: list[RepresentationCandidate]
    selected: RepresentationCandidate | None
    reason: str
    errors: list[str] = field(default_factory=list)

    @property
    def media_type(self) -> str | None:
        return self.selected.media_type if self.selected else None

    @property
    def content_encoding(self) -> str | None:
        return self.selected.content_encoding if self.selected else None

    @property
    def acceptable(self) -> bool:
        return self.selected is not None

    def to_dict(self) -> dict[str, object]:
        return {
            "accept": self.accept_raw,
            "accept_encoding": self.accept_encoding_raw,
            "media_candidates": [candidate.to_dict() for candidate in self.media_candidates],
            "encoding_candidates": [
                candidate.to_dict() for candidate in self.encoding_candidates
            ],
            "representation_candidates": [
                candidate.to_dict() for candidate in self.representation_candidates
            ],
            "selected": self.selected.to_dict() if self.selected else None,
            "reason": self.reason,
            "errors": self.errors,
        }


def _parse_accept(accept_header: str | None) -> tuple[list[MediaRange], list[str]]:
    errors: list[str] = []
    if accept_header is None:
        return [MediaRange("*/*", "*", "*", 1.0, 0)], errors
    if not accept_header.strip():
        return [], ["Accept header is empty"]

    ranges: list[MediaRange] = []
    try:
        items = split_http_list(accept_header)
    except HeaderParseError as exc:
        return [], [str(exc)]

    for index, raw in enumerate(items):
        if not raw:
            errors.append(f"ignored empty Accept item at index {index}")
            continue
        try:
            media_type, parameters, q = _parse_parameters(raw)
            main, separator, subtype = media_type.lower().partition("/")
            if not separator or not main or not subtype or "/" in subtype:
                raise HeaderParseError(f"invalid media range: {raw!r}")
            if main == "*" and subtype != "*":
                raise HeaderParseError(f"invalid media range: {raw!r}")
            if main != "*" and not _TOKEN_RE.fullmatch(main):
                raise HeaderParseError(f"invalid media type: {main!r}")
            if subtype != "*" and not _TOKEN_RE.fullmatch(subtype):
                raise HeaderParseError(f"invalid media subtype: {subtype!r}")
            ranges.append(MediaRange(raw, main, subtype, q, index))
        except HeaderParseError as exc:
            errors.append(str(exc))
    return ranges, errors


def _media_candidates(
    accept_header: str | None,
    media_types: Iterable[str],
) -> tuple[list[MediaCandidate], list[str]]:
    ranges, errors = _parse_accept(accept_header)
    candidates: list[MediaCandidate] = []

    for media_type in media_types:
        type_name, subtype_name = media_type.split("/", 1)
        matches: list[MediaRange] = []
        for media_range in ranges:
            if media_range.media_type not in ("*", type_name):
                continue
            if media_range.subtype not in ("*", subtype_name):
                continue
            matches.append(media_range)

        if not matches:
            candidates.append(
                MediaCandidate(
                    media_type,
                    0.0,
                    "no matching Accept range",
                    None,
                    0,
                    math.inf,
                    False,
                )
            )
            continue

        highest_specificity = max(item.specificity for item in matches)
        specific_matches = [
            item for item in matches if item.specificity == highest_specificity
        ]
        best = max(specific_matches, key=lambda item: (item.q, -item.index))
        kind = (
            "exact"
            if best.specificity == 2
            else "type wildcard"
            if best.specificity == 1
            else "full wildcard"
        )
        candidates.append(
            MediaCandidate(
                media_type,
                best.q,
                f"{kind} match {best.raw!r}; q={best.q:g}",
                f"{best.media_type}/{best.subtype}",
                best.specificity,
                best.index,
                best.is_wildcard,
            )
        )
    return candidates, errors


def _parse_accept_encoding(
    header: str | None,
) -> tuple[list[tuple[str, float, str, int]], list[str]]:
    errors: list[str] = []
    if header is None:
        return [("identity", 1.0, "header absent; identity is the server default", -1)], errors
    if not header.strip():
        return [("identity", 1.0, "empty header; identity is the server default", -1)], errors

    parsed: list[tuple[str, float, str, int]] = []
    try:
        items = split_http_list(header)
    except HeaderParseError as exc:
        return [("identity", 1.0, "invalid header; identity fallback", -1)], [str(exc)]

    for index, raw in enumerate(items):
        if not raw:
            errors.append(f"ignored empty Accept-Encoding item at index {index}")
            continue
        try:
            coding, _parameters, q = _parse_parameters(raw)
            coding = coding.strip().lower()
            if not _TOKEN_RE.fullmatch(coding) and coding != "*":
                raise HeaderParseError(f"invalid content coding: {coding!r}")
            if coding == "x-gzip":
                coding = "gzip"
            parsed.append((coding, q, raw, index))
        except HeaderParseError as exc:
            errors.append(str(exc))
    return parsed, errors


def _encoding_candidates(
    header: str | None,
) -> tuple[list[EncodingCandidate], list[str]]:
    parsed, errors = _parse_accept_encoding(header)
    candidates: list[EncodingCandidate] = []

    explicit_by_coding: dict[str, list[tuple[str, float, str, int]]] = {}
    wildcard_entries: list[tuple[str, float, str, int]] = []
    for entry in parsed:
        coding = entry[0]
        if coding == "*":
            wildcard_entries.append(entry)
        else:
            explicit_by_coding.setdefault(coding, []).append(entry)

    for coding in SUPPORTED_ENCODINGS:
        explicit_entries = explicit_by_coding.get(coding, [])
        if explicit_entries:
            best = max(explicit_entries, key=lambda item: (item[1], -item[3]))
            candidates.append(
                EncodingCandidate(
                    content_encoding=coding,
                    q=best[1],
                    source=f"explicit coding {best[2]!r}; q={best[1]:g}",
                    matched=coding,
                    specificity=2,
                    client_index=best[3],
                    wildcard_hit=False,
                    explicit=True,
                )
            )
            continue

        if wildcard_entries:
            best_wildcard = max(
                wildcard_entries, key=lambda item: (item[1], -item[3])
            )
            source = (
                f"wildcard {best_wildcard[2]!r}; q={best_wildcard[1]:g}"
                if coding != "identity"
                else (
                    "identity default, but wildcard q=0 excludes it"
                    if best_wildcard[1] == 0.0
                    else "identity default; wildcard does not lower its q"
                )
            )
            if coding == "identity":
                q = 0.0 if best_wildcard[1] == 0.0 else 1.0
            else:
                q = best_wildcard[1]
            candidates.append(
                EncodingCandidate(
                    content_encoding=coding,
                    q=q,
                    source=source,
                    matched="*",
                    specificity=0 if coding == "identity" else 1,
                    client_index=math.inf if coding == "identity" else best_wildcard[3],
                    wildcard_hit=True,
                    explicit=False,
                )
            )
            continue

        if coding == "identity":
            candidates.append(
                EncodingCandidate(
                    content_encoding="identity",
                    q=1.0,
                    source="identity default; acceptable unless explicitly excluded",
                    matched=None,
                    specificity=0,
                    client_index=math.inf,
                    wildcard_hit=False,
                    explicit=False,
                )
            )
        else:
            candidates.append(
                EncodingCandidate(
                    content_encoding=coding,
                    q=0.0,
                    source="coding not listed by client",
                    matched=None,
                    specificity=0,
                    client_index=math.inf,
                    wildcard_hit=False,
                    explicit=False,
                )
            )
    return candidates, errors


def negotiate(
    accept_header: str | None,
    accept_encoding_header: str | None,
    *,
    media_types: Iterable[str] = SUPPORTED_MEDIA_TYPES,
    encodings: Iterable[str] = SUPPORTED_ENCODINGS,
) -> NegotiationResult:
    """Choose one media type/content-coding pair using q values.

    The most specific Accept or Accept-Encoding range determines a candidate's q.
    Representation quality is media_q * encoding_q. Ties prefer the media type,
    explicit client entries, client order, then server order.
    """
    media_candidates, media_errors = _media_candidates(accept_header, media_types)
    encoding_candidates, encoding_errors = _encoding_candidates(accept_encoding_header)

    allowed_media = list(media_types)
    allowed_encodings = list(encodings)
    media_candidates = [
        candidate for candidate in media_candidates if candidate.media_type in allowed_media
    ]
    encoding_candidates = [
        candidate
        for candidate in encoding_candidates
        if candidate.content_encoding in allowed_encodings
    ]

    combinations: list[RepresentationCandidate] = []
    for media_index, media in enumerate(media_candidates):
        if not media.acceptable:
            continue
        for encoding_index, encoding in enumerate(encoding_candidates):
            if not encoding.acceptable:
                continue
            combinations.append(
                RepresentationCandidate(
                    media_type=media.media_type,
                    content_encoding=encoding.content_encoding,
                    q=media.q * encoding.q,
                    media_q=media.q,
                    encoding_q=encoding.q,
                    media_source=media.source,
                    encoding_source=encoding.source,
                    media_specificity=media.specificity,
                    encoding_specificity=encoding.specificity,
                    media_index=media.client_index,
                    encoding_index=encoding.client_index,
                    server_index=media_index * 10 + encoding_index,
                )
            )

    def rank(candidate: RepresentationCandidate) -> tuple[float, ...]:
        return (
            candidate.q,
            candidate.media_q,
            candidate.encoding_q,
            float(candidate.media_specificity),
            float(candidate.encoding_specificity),
            -float(candidate.media_index),
            -float(candidate.encoding_index),
            -float(candidate.server_index),
        )

    combinations.sort(key=rank, reverse=True)
    selected = combinations[0] if combinations else None

    if selected:
        reason = (
            f"selected {selected.media_type} with {selected.content_encoding}: "
            f"q={selected.media_q:g} (media) * {selected.encoding_q:g} (encoding) "
            f"= {selected.q:g}; highest-ranked acceptable combination"
        )
    elif not any(candidate.acceptable for candidate in media_candidates):
        reason = "no supported media type has q > 0"
    else:
        reason = "no supported content encoding has q > 0"

    return NegotiationResult(
        accept_raw=accept_header,
        accept_encoding_raw=accept_encoding_header,
        media_candidates=media_candidates,
        encoding_candidates=encoding_candidates,
        representation_candidates=combinations,
        selected=selected,
        reason=reason,
        errors=media_errors + encoding_errors,
    )
