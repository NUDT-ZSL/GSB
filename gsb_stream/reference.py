"""Whole-document reference traversal using the same canonical event model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Iterator

from .model import PagePayload
from .xmlpages import ExtractedPage, XmlPageExtractor


@dataclass(frozen=True)
class ReferenceEvent:
    index: int
    page_id: str
    node: dict[str, object]
    closed_at: int

    @classmethod
    def from_extracted(cls, index: int, page: ExtractedPage) -> "ReferenceEvent":
        return cls(
            index=index,
            page_id=page.payload.page_id,
            node=page.payload.node,
            closed_at=page.closed_at,
        )

    def semantic_dict(self, include_position: bool = False) -> dict[str, object]:
        result: dict[str, object] = {
            "index": self.index,
            "page_id": self.page_id,
            "node": self.node,
        }
        if include_position:
            result["closed_at"] = self.closed_at
        return result

    def payload(self) -> PagePayload:
        return PagePayload(self.page_id, self.node)


@dataclass
class ReferenceDocument:
    doc_id: str
    start_byte: int
    end_byte: int
    accepted: bool
    events: list[ReferenceEvent] = field(default_factory=list)
    error: dict[str, object] | None = None
    root_valid: bool = True
    root_closed_at: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "doc_id": self.doc_id,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
            "status": "accepted" if self.accepted else "rejected",
            "root_valid": self.root_valid,
            "root_closed_at": self.root_closed_at,
            "error": self.error,
            "events": [
                event.semantic_dict(include_position=True) for event in self.events
            ],
        }


def parse_document_reference(
    document: bytes,
    start_byte: int = 0,
    fallback_doc_id: str | None = None,
) -> ReferenceDocument:
    """Read a complete standalone document in one call.

    This is the reference traversal used to produce truth.  It deliberately
    uses the same XML event model as the streaming kernel while avoiding any
    chunk-boundary or cross-document framing logic.
    """

    events: list[ReferenceEvent] = []
    extractor = XmlPageExtractor(
        start_byte=start_byte,
        on_page=lambda page: events.append(
            ReferenceEvent.from_extracted(len(events), page)
        ),
    )
    extractor.feed(document)
    extractor.finish()

    doc_id = (
        extractor.root_attrs.get("id")
        or extractor.root_attrs.get("doc-id")
        or fallback_doc_id
        or "document"
    )
    accepted = extractor.accepted and extractor.structurally_valid_root
    end_byte = (
        extractor.root_closed_at
        if extractor.root_closed_at is not None
        else (
            extractor.error.absolute_byte
            if extractor.error is not None
            else start_byte + len(document)
        )
    )
    return ReferenceDocument(
        doc_id=doc_id,
        start_byte=start_byte,
        end_byte=end_byte,
        accepted=accepted,
        events=events,
        error=extractor.error.to_dict() if extractor.error is not None else None,
        root_valid=extractor.structurally_valid_root,
        root_closed_at=extractor.root_closed_at,
    )


def reference_events_for_documents(
    documents: Iterable[ReferenceDocument],
) -> Iterator[tuple[ReferenceDocument, list[ReferenceEvent]]]:
    for document in documents:
        yield document, list(document.events)
