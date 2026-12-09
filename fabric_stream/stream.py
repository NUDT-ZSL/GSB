"""Compatibility facade for the stream-level framer/parser."""

from .parser import (
    DocumentFramer,
    DocumentResult,
    FramedDocument,
    StreamParser,
    parse_bytes,
)

__all__ = [
    "DocumentFramer",
    "DocumentResult",
    "FramedDocument",
    "StreamParser",
    "parse_bytes",
]
