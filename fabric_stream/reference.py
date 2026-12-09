"""Independent whole-document reference built from generator-known boundaries."""

from __future__ import annotations

from typing import Any

from .generator import Corpus
from .offsets import ByteCharIndex
from .parser import DocumentEventParser


def reference_corpus(corpus: Corpus) -> dict[str, Any]:
    """Return canonical whole-feed events and document records for a corpus."""

    global_index = ByteCharIndex(corpus.data)
    events: list[dict[str, Any]] = []
    documents: list[dict[str, Any]] = []
    seq = 0

    for metadata in corpus.documents:
        doc_index = int(metadata["doc_index"])
        byte_start = int(metadata["byte_start"])
        document_end = int(metadata["document_byte_end"])
        segment = corpus.data[byte_start:document_end]
        char_base = global_index.char_offset(byte_start)

        document_parser = DocumentEventParser(
            segment,
            doc_index=doc_index,
            byte_base=byte_start,
            char_base=char_base,
        )
        try:
            result = document_parser.parse()
        finally:
            document_parser.close()

        for event in result.events:
            event["seq"] = seq
            seq += 1
            events.append(event)

        documents.append(
            {
                "doc_index": doc_index,
                "byte_start": byte_start,
                "byte_end": document_end,
                "char_start": char_base,
                "char_end": char_base + ByteCharIndex(segment).char_count,
                "status": result.status,
                "event_count": result.event_count,
                "error": result.error,
                "generator_fault": metadata.get("fault"),
            }
        )

    return {"events": events, "documents": documents, "summary": corpus.summary()}


def compare_events(
    actual: list[dict[str, Any]], expected: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Compare ordered event records and return structured differences."""

    differences: list[dict[str, Any]] = []
    if len(actual) != len(expected):
        differences.append(
            {
                "kind": "length_mismatch",
                "actual": len(actual),
                "expected": len(expected),
            }
        )

    compare_keys = (
        "seq",
        "doc_index",
        "kind",
        "path",
        "byte_start",
        "byte_end",
        "char_start",
        "char_end",
        "text",
        "attrs",
        "error_code",
        "error_name",
        "doc_byte_start",
    )
    for index, (actual_event, expected_event) in enumerate(zip(actual, expected)):
        field_differences = []
        for key in compare_keys:
            if actual_event.get(key) != expected_event.get(key):
                field_differences.append(
                    {
                        "field": key,
                        "actual": actual_event.get(key),
                        "expected": expected_event.get(key),
                    }
                )
        if field_differences:
            differences.append(
                {"kind": "event_mismatch", "seq": index, "fields": field_differences}
            )
    return differences
