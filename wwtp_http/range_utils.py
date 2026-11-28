from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime

_RANGE_RE = re.compile(r"^(?P<start>\d*)-(?P<end>\d*)$")
_ETAG_RE = re.compile(r'^(?P<weak>W/)?"(?P<opaque>[^"]*)"$')


class RangeError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1


def parse_range_header(value: str, total_length: int) -> ByteRange:
    """Parse one bytes range and return a clamped, satisfiable interval."""
    if total_length < 0:
        raise ValueError("total_length must be non-negative")
    if "," in value:
        raise RangeError(
            "multiple_ranges_unsupported",
            "Only a single byte range is supported.",
        )

    unit, separator, interval = value.partition("=")
    if not separator:
        raise RangeError("invalid_range_syntax", "Range header must contain '='.")
    if unit.strip().lower() != "bytes":
        raise RangeError(
            "unsupported_range_unit",
            f"Unsupported range unit: {unit.strip()!r}; only 'bytes' is supported.",
        )

    interval = interval.strip()
    match = _RANGE_RE.fullmatch(interval)
    if not match:
        raise RangeError(
            "invalid_range_syntax",
            "Byte range must be start-end, start-, or -suffix.",
        )

    start_text = match.group("start")
    end_text = match.group("end")
    if not start_text and not end_text:
        raise RangeError("invalid_range_syntax", "Byte range cannot be empty.")

    if total_length == 0:
        raise RangeError(
            "range_not_satisfiable",
            "The selected representation has zero bytes.",
        )

    if not start_text:
        suffix_length = int(end_text)
        if suffix_length == 0:
            raise RangeError(
                "range_not_satisfiable",
                "A zero-length suffix range is not satisfiable.",
            )
        start = max(0, total_length - suffix_length)
        end = total_length - 1
        return ByteRange(start, end)

    start = int(start_text)
    if start >= total_length:
        raise RangeError(
            "range_not_satisfiable",
            f"Range start {start} is beyond representation length {total_length}.",
        )

    if not end_text:
        return ByteRange(start, total_length - 1)

    end = int(end_text)
    if start > end:
        raise RangeError(
            "range_not_satisfiable",
            f"Range start {start} is greater than range end {end}.",
        )
    return ByteRange(start, min(end, total_length - 1))


def parse_strong_etag(value: str) -> str | None:
    """Return the opaque tag for a strong entity-tag, otherwise None."""
    match = _ETAG_RE.fullmatch(value.strip())
    if not match or match.group("weak"):
        return None
    return match.group("opaque")


def etag_opaque(value: str) -> str | None:
    """Return an entity-tag's opaque value, accepting weak and strong tags."""
    match = _ETAG_RE.fullmatch(value.strip())
    if not match:
        return None
    return match.group("opaque")


def parse_http_date(value: str):
    try:
        parsed = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def if_range_matches(
    value: str,
    *,
    current_etag: str,
    current_last_modified: str,
) -> tuple[bool, str]:
    """Evaluate If-Range using strong ETag comparison or HTTP-date equality."""
    candidate = value.strip()
    if not candidate:
        return False, "If-Range is empty; Range ignored"

    if candidate.startswith('"') or candidate.startswith("W/"):
        if candidate.startswith("W/"):
            return False, "weak ETag is not a valid If-Range validator; Range ignored"
        candidate_opaque = parse_strong_etag(candidate)
        current_opaque = parse_strong_etag(current_etag)
        if candidate_opaque is None:
            return False, "malformed If-Range ETag; Range ignored"
        if current_opaque is None:
            return False, "current ETag is not strong; Range ignored"
        if candidate_opaque == current_opaque:
            return True, "strong ETag matches; Range applied"
        return False, "strong ETag does not match; Range ignored"

    candidate_date = parse_http_date(candidate)
    current_date = parse_http_date(current_last_modified)
    if candidate_date is None:
        return False, "invalid If-Range format; Range ignored"
    if current_date is None:
        return False, "current Last-Modified is invalid; Range ignored"
    if candidate_date == current_date:
        return True, "HTTP-date equals Last-Modified; Range applied"
    return False, "HTTP-date does not equal Last-Modified; Range ignored"
