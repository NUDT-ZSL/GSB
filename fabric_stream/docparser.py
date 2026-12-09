"""Compatibility facade for single-document Expat event parsing."""

from typing import Any

from .parser import DocumentEventParser, DocumentResult

DocumentParser = DocumentEventParser


def parse_document(
    segment: bytes,
    doc_index: int = 0,
    byte_base: int = 0,
    char_base: int = 0,
) -> DocumentResult:
    parser = DocumentEventParser(
        segment,
        doc_index=doc_index,
        byte_base=byte_base,
        char_base=char_base,
    )
    try:
        return parser.parse()
    finally:
        parser.close()


__all__ = ["DocumentParser", "DocumentEventParser", "DocumentResult", "parse_document"]
