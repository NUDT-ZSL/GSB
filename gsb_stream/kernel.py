"""Incremental multi-document delivery kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator, Sequence

from .model import PagePayload
from .xmlpages import ExtractedPage, ROOT_TAG, XmlError, XmlPageExtractor


DOCUMENT_SEPARATOR = b"\x1e"
PARSER_SLICE_BYTES = 4096


class BackpressurePaused(RuntimeError):
    """Raised when more input is fed while the kernel is paused."""


@dataclass(frozen=True)
class EventBoundary:
    index: int
    page_id: str
    closed_at: int
    delivered_at: int
    chunk_bytes: int

    def to_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "page_id": self.page_id,
            "closed_at": self.closed_at,
            "delivered_at": self.delivered_at,
            "delay_bytes": self.delivered_at - self.closed_at,
            "chunk_bytes": self.chunk_bytes,
        }


@dataclass(frozen=True)
class PageEvent:
    doc_id: str
    doc_ordinal: int
    index: int
    page_id: str
    node: dict[str, object]
    closed_at: int
    delivered_at: int
    chunk_bytes: int

    def payload(self) -> PagePayload:
        return PagePayload(self.page_id, self.node)

    def semantic_dict(self, include_position: bool = True) -> dict[str, object]:
        result: dict[str, object] = {
            "doc_id": self.doc_id,
            "doc_ordinal": self.doc_ordinal,
            "index": self.index,
            "page_id": self.page_id,
            "node": self.node,
        }
        if include_position:
            result.update(
                {
                    "closed_at": self.closed_at,
                    "delivered_at": self.delivered_at,
                    "chunk_bytes": self.chunk_bytes,
                }
            )
        return result

    def boundary(self) -> EventBoundary:
        return EventBoundary(
            index=self.index,
            page_id=self.page_id,
            closed_at=self.closed_at,
            delivered_at=self.delivered_at,
            chunk_bytes=self.chunk_bytes,
        )


@dataclass
class DocumentLedger:
    ordinal: int
    doc_id: str
    start_byte: int
    recovered_after_rejection: bool = False
    status: str = "pending"
    end_byte: int | None = None
    received_end_byte: int | None = None
    root_closed_at: int | None = None
    error: dict[str, object] | None = None
    events: list[EventBoundary] = field(default_factory=list)
    first_event: EventBoundary | None = None
    recovery_first_event: EventBoundary | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "ordinal": self.ordinal,
            "doc_id": self.doc_id,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
            "received_end_byte": self.received_end_byte,
            "root_closed_at": self.root_closed_at,
            "status": self.status,
            "rejected": self.status == "rejected",
            "error": dict(self.error) if self.error is not None else None,
            "delivered_event_count": len(self.events),
            "event_boundaries": [boundary.to_dict() for boundary in self.events],
            "first_event": self.first_event.to_dict() if self.first_event else None,
            "recovered_after_rejection": self.recovered_after_rejection,
            "recovery_first_event": (
                self.recovery_first_event.to_dict()
                if self.recovery_first_event is not None
                else None
            ),
        }


@dataclass
class DeliveryLedger:
    documents: list[DocumentLedger] = field(default_factory=list)

    def append(self, document: DocumentLedger) -> None:
        self.documents.append(document)

    def to_dict(self) -> dict[str, object]:
        accepted = sum(1 for document in self.documents if document.status == "accepted")
        rejected = sum(1 for document in self.documents if document.status == "rejected")
        pending = sum(1 for document in self.documents if document.status == "pending")
        return {
            "documents": [document.to_dict() for document in self.documents],
            "totals": {
                "documents": len(self.documents),
                "accepted": accepted,
                "rejected": rejected,
                "pending": pending,
                "delivered_events": sum(
                    len(document.events) for document in self.documents
                ),
                "recovery_events": sum(
                    1
                    for document in self.documents
                    if document.recovery_first_event is not None
                ),
            },
        }

    def event_boundaries(self) -> list[dict[str, object]]:
        result: list[dict[str, object]] = []
        for document in self.documents:
            for boundary in document.events:
                item = boundary.to_dict()
                item["doc_id"] = document.doc_id
                item["doc_ordinal"] = document.ordinal
                result.append(item)
        return result


@dataclass(frozen=True)
class FeedResult:
    delivered: tuple[PageEvent, ...] = ()
    paused: bool = False
    completed: bool = False
    documents_finalized: int = 0

    @property
    def delivered_count(self) -> int:
        return len(self.delivered)


EventConsumer = Callable[[PageEvent], bool | None]


@dataclass
class _CurrentDocument:
    ledger: DocumentLedger
    extractor: XmlPageExtractor
    dead: bool = False


@dataclass(frozen=True)
class _QueuedEvent:
    event: PageEvent
    ledger: DocumentLedger


class StreamKernel:
    """Deliver complete page entries from a chunked XML document stream.

    A stream is zero or more standalone XML documents separated by the ASCII
    record separator ``\x1e``.  Each document has a ``<repair-document>`` root
    and may contain any number of nested ``<page>`` elements.  A page is
    delivered exactly when its closing tag has been parsed.

    The consumer callback may return ``False`` to request backpressure after
    receiving that event.  ``resume()`` restores delivery from the retained
    kernel state.  ``cancel()`` is a recorded pause: already delivered
    boundaries remain in the ledger and can be resumed.
    """

    def __init__(
        self,
        on_event: EventConsumer | None = None,
        parser_slice_bytes: int = PARSER_SLICE_BYTES,
    ) -> None:
        if parser_slice_bytes < 1:
            raise ValueError("parser_slice_bytes must be positive")
        self.on_event = on_event
        self.parser_slice_bytes = parser_slice_bytes
        self.ledger = DeliveryLedger()

        self._incoming = bytearray()
        self._incoming_abs = 0
        self._read_pos = 0
        self._parse_slice_end = 0
        self._active_chunk_bytes = 0
        self._current: _CurrentDocument | None = None
        self._pending: list[_QueuedEvent] = []
        self._paused = False
        self._pause_requested = False
        self._cancelled = False
        self._completed = False
        self._end_started = False
        self._ending_boundary: int | None = None
        self._delivered_this_call: list[PageEvent] = []
        self._finalized_this_call = 0

    @property
    def bytes_read(self) -> int:
        return self._read_pos

    @property
    def paused(self) -> bool:
        return self._paused or self._pause_requested

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def completed(self) -> bool:
        return self._completed

    def pause(self) -> None:
        if self._completed:
            raise RuntimeError("kernel is completed")
        self._paused = True

    def cancel(self) -> None:
        if self._completed:
            raise RuntimeError("kernel is completed")
        self._cancelled = True
        self._paused = True

    def resume(self) -> FeedResult:
        if self._completed:
            raise RuntimeError("kernel is completed")
        self._delivered_this_call = []
        self._finalized_this_call = 0
        self._paused = False
        self._pause_requested = False
        self._cancelled = False

        self._flush_pending()
        if not self.paused:
            self._process_incoming()
        if self.paused:
            self._paused = True
        return self._result()

    def feed(self, chunk: bytes) -> FeedResult:
        if self._completed:
            raise RuntimeError("kernel is completed")
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise TypeError("chunk must be bytes-like")
        if self.paused:
            raise BackpressurePaused("resume() before feeding another chunk")
        if self._incoming:
            raise RuntimeError("internal incoming buffer was not drained")

        payload = bytes(chunk)
        self._delivered_this_call = []
        self._finalized_this_call = 0
        self._incoming = bytearray(payload)
        self._incoming_abs = self._read_pos
        self._read_pos += len(payload)
        self._active_chunk_bytes = len(payload)
        self._process_incoming()
        if self.paused:
            self._paused = True
        return self._result()

    def finish(self) -> FeedResult:
        if self._completed:
            raise RuntimeError("kernel is completed")
        if self.paused:
            raise BackpressurePaused("resume() before finishing")

        self._delivered_this_call = []
        self._finalized_this_call = 0
        self._process_incoming()
        if self.paused:
            self._paused = True
            return self._result()

        if self._current is not None:
            self._parse_slice_end = self._read_pos
            self._finalize_current(self._read_pos)
        self._completion_sync()
        return self._result()

    def _completion_sync(self) -> None:
        if self._pending:
            self._paused = True
            return
        self._completed = True

    def _result(self) -> FeedResult:
        return FeedResult(
            delivered=tuple(self._delivered_this_call),
            paused=self.paused,
            completed=self._completed,
            documents_finalized=self._finalized_this_call,
        )

    def _process_incoming(self) -> None:
        while not self.paused and self._incoming:
            if self._current is None:
                if self._incoming[0:1] == DOCUMENT_SEPARATOR:
                    del self._incoming[0]
                    self._incoming_abs += 1
                    continue
                self._start_document(self._incoming_abs)

            separator_index = self._incoming.find(DOCUMENT_SEPARATOR)
            if separator_index < 0:
                piece = bytes(self._incoming)
                piece_abs = self._incoming_abs
                consumed = self._feed_piece(piece, piece_abs)
                if consumed:
                    del self._incoming[:consumed]
                    self._incoming_abs += consumed
                break

            piece = bytes(self._incoming[:separator_index])
            piece_abs = self._incoming_abs
            consumed = self._feed_piece(piece, piece_abs)
            if consumed:
                del self._incoming[:consumed]
                self._incoming_abs += consumed
            if self.paused:
                break
            if consumed < len(piece):
                break

            separator_abs = piece_abs + len(piece)
            if self._current is not None:
                self._parse_slice_end = separator_abs
                self._finalize_current(separator_abs)
            if self._incoming:
                del self._incoming[0]
                self._incoming_abs += 1

    def _start_document(self, start_byte: int) -> None:
        ordinal = len(self.ledger.documents)
        previous = self.ledger.documents[-1] if self.ledger.documents else None
        recovered = previous is not None and previous.status == "rejected"
        ledger = DocumentLedger(
            ordinal=ordinal,
            doc_id=f"document-{ordinal}",
            start_byte=start_byte,
            recovered_after_rejection=recovered,
        )
        self.ledger.append(ledger)
        extractor = XmlPageExtractor(
            start_byte=start_byte,
            on_page=lambda extracted: self._on_page(ledger, extractor, extracted),
        )
        self._current = _CurrentDocument(ledger=ledger, extractor=extractor)

    def _feed_piece(self, piece: bytes, absolute_start: int) -> int:
        """Feed a piece with no separator.

        Returns the number of bytes consumed.  A syntax error consumes the
        remainder because it cannot belong to a later document.  A pause
        consumes only the prefix already handed to Expat.
        """

        offset = 0
        while offset < len(piece):
            if self.paused:
                break
            current = self._current
            if current is None or current.dead:
                return len(piece)

            slice_end = min(len(piece), offset + self.parser_slice_bytes)
            data = piece[offset:slice_end]
            self._parse_slice_end = absolute_start + slice_end
            ok = current.extractor.feed(data)
            offset = slice_end
            if not ok:
                self._reject_current(current, current.extractor.error)
                return len(piece)
            if self._pause_requested:
                break
        return offset

    def _sync_doc_id(self, ledger: DocumentLedger, extractor: XmlPageExtractor) -> None:
        attrs = extractor.root_attrs
        doc_id = attrs.get("id") or attrs.get("doc-id")
        if doc_id:
            ledger.doc_id = doc_id

    def _on_page(
        self,
        ledger: DocumentLedger,
        extractor: XmlPageExtractor,
        extracted: ExtractedPage,
    ) -> None:
        self._sync_doc_id(ledger, extractor)
        chunk_bytes = self._active_chunk_bytes
        event = PageEvent(
            doc_id=ledger.doc_id,
            doc_ordinal=ledger.ordinal,
            index=len(ledger.events)
            + sum(1 for queued in self._pending if queued.ledger is ledger),
            page_id=extracted.payload.page_id,
            node=extracted.payload.node,
            closed_at=extracted.closed_at,
            delivered_at=self._parse_slice_end,
            chunk_bytes=chunk_bytes,
        )
        self._deliver_or_queue(event, ledger)

    def _deliver_or_queue(self, event: PageEvent, ledger: DocumentLedger) -> None:
        if self.paused:
            self._pending.append(_QueuedEvent(event=event, ledger=ledger))
            return
        self._deliver(event, ledger)

    def _deliver(self, event: PageEvent, ledger: DocumentLedger) -> None:
        boundary = event.boundary()
        ledger.events.append(boundary)
        if ledger.first_event is None:
            ledger.first_event = boundary

        if ledger.ordinal > 0:
            previous = self.ledger.documents[ledger.ordinal - 1]
            if (
                previous.status == "rejected"
                and previous.recovery_first_event is None
            ):
                previous.recovery_first_event = boundary

        self._delivered_this_call.append(event)
        if self.on_event is not None:
            accepted = self.on_event(event)
            if accepted is False:
                self._pause_requested = True

    def _flush_pending(self) -> None:
        while self._pending and not self.paused:
            queued = self._pending.pop(0)
            self._deliver(queued.event, queued.ledger)

    def _reject_current(
        self, current: _CurrentDocument, error: XmlError | None
    ) -> None:
        current.dead = True
        self._sync_doc_id(current.ledger, current.extractor)
        current.ledger.status = "rejected"
        current.ledger.error = (
            error.to_dict()
            if error is not None
            else {
                "code": "xml-error",
                "message": "XML parser rejected the document",
                "absolute_byte": self._parse_slice_end,
            }
        )
        current.ledger.end_byte = (
            error.absolute_byte if error is not None else self._parse_slice_end
        )

    def _finalize_current(self, boundary_byte: int) -> None:
        current = self._current
        if current is None:
            return
        ledger = current.ledger
        extractor = current.extractor
        self._sync_doc_id(ledger, extractor)

        if not current.dead:
            ok = extractor.finish()
            if not ok:
                self._reject_current(current, extractor.error)

        ledger.received_end_byte = boundary_byte
        if not current.dead:
            ledger.root_closed_at = extractor.root_closed_at
            if extractor.accepted and extractor.structurally_valid_root:
                ledger.status = "accepted"
                ledger.end_byte = extractor.root_closed_at
            else:
                ledger.status = "rejected"
                ledger.end_byte = (
                    extractor.error.absolute_byte
                    if extractor.error is not None
                    else (
                        extractor.root_closed_at
                        if extractor.root_closed_at is not None
                        else boundary_byte
                    )
                )
                if extractor.error is not None:
                    ledger.error = extractor.error.to_dict()
                elif extractor.root_name != ROOT_TAG:
                    ledger.error = {
                        "code": "invalid-root",
                        "message": (
                            f"expected <{ROOT_TAG}> root, got "
                            f"{extractor.root_name!r}"
                        ),
                        "absolute_byte": ledger.start_byte,
                    }
                else:
                    ledger.error = {
                        "code": "unclosed-document",
                        "message": "document root was not closed",
                        "absolute_byte": boundary_byte,
                    }

        self._current = None
        self._finalized_this_call += 1


def stream_events(
    chunks: Iterable[bytes],
    on_event: EventConsumer | None = None,
    parser_slice_bytes: int = PARSER_SLICE_BYTES,
) -> DeliveryLedger:
    """Convenience runner that returns the ledger after a complete input."""

    kernel = StreamKernel(
        on_event=on_event,
        parser_slice_bytes=parser_slice_bytes,
    )
    for chunk in chunks:
        kernel.feed(chunk)
    kernel.finish()
    return kernel.ledger


def collect_stream_events(chunks: Iterable[bytes]) -> tuple[list[PageEvent], DeliveryLedger]:
    events: list[PageEvent] = []

    def collect(event: PageEvent) -> None:
        events.append(event)

    ledger = stream_events(chunks, on_event=collect)
    return events, ledger
