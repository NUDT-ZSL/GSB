"""Streaming multi-document archive parser.

The public ``StreamParser`` accepts arbitrary byte chunks.  A deterministic
document framer accumulates split markers and releases one complete XML
document segment at each declaration boundary or at EOF.  Each segment is parsed
by a standard-library Expat parser.  All offsets are converted back to the
original stream coordinate system and are independent of chunk boundaries.
"""

from __future__ import annotations

import re
import xml.parsers.expat as expat
from dataclasses import dataclass, field
from collections.abc import Iterable
from typing import Any, Callable

from .offsets import ByteCharIndex, find_tag_end, utf8_char_len


@dataclass(frozen=True)
class FramedDocument:
    byte_start: int
    segment: bytes
    final: bool = False
    whitespace_only: bool = False


@dataclass
class FramerOutput:
    documents: list[FramedDocument] = field(default_factory=list)
    skipped_prefix: bytes = b""


class DocumentFramer:
    """Incrementally split a concatenated XML document byte stream.

    Document starts are the ASCII marker ``<?xml``.  The scanner is CDATA and
    comment aware so a literal marker inside such lexical sections is ignored.
    Marker bytes split across incoming chunks remain in ``pending`` until the
    complete marker arrives.
    """

    MARKER = b"<?xml"
    _TOKEN_RE = re.compile(
        rb"<!\[CDATA\[|<!--|-->|\]\]>|<\?xml|<\?|\?>"
    )

    def __init__(self) -> None:
        self.pending = bytearray()
        self.base = 0
        self.started = False

    @staticmethod
    def _declaration_positions(data: bytes) -> list[int]:
        positions: list[int] = []
        state = "normal"
        for match in DocumentFramer._TOKEN_RE.finditer(data):
            token = match.group(0)
            if state == "cdata":
                if token == b"]]>":
                    state = "normal"
                continue
            if state == "comment":
                if token == b"-->":
                    state = "normal"
                continue
            if state == "pi":
                if token == b"?>":
                    state = "normal"
                continue

            if token == b"<?xml":
                positions.append(match.start())
                state = "pi"
            elif token == b"<![CDATA[":
                state = "cdata"
            elif token == b"<!--":
                state = "comment"
            elif token == b"<?":
                state = "pi"
            # b"?>" in normal state is harmless lexical text.
        return positions

    def feed(self, chunk: bytes | bytearray | memoryview) -> FramerOutput:
        incoming = bytes(chunk)
        combined = bytes(self.pending) + incoming if self.pending else incoming
        positions = self._declaration_positions(combined)
        output = FramerOutput()

        if not positions:
            self.pending = bytearray(combined)
            return output

        work = combined
        if not self.started:
            first = positions[0]
            output.skipped_prefix = combined[:first]
            self.base += first
            work = combined[first:]
            positions = [pos - first for pos in positions]
            self.started = True

        if len(positions) == 1:
            self.pending = bytearray(work)
            return output

        for index in range(len(positions) - 1):
            start = positions[index]
            end = positions[index + 1]
            segment = work[start:end]
            output.documents.append(
                FramedDocument(byte_start=self.base + start, segment=segment)
            )

        last = positions[-1]
        self.base += last
        self.pending = bytearray(work[last:])
        return output

    def finish(self) -> FramedDocument | None:
        if not self.pending:
            return None
        data = bytes(self.pending)
        start = self.base
        if not self.started and not data.strip():
            return FramedDocument(byte_start=start, segment=data, final=True, whitespace_only=True)
        return FramedDocument(byte_start=start, segment=data, final=True)


@dataclass
class DocumentResult:
    events: list[dict[str, Any]]
    status: str
    error: dict[str, Any] | None
    event_count: int


class DocumentEventParser:
    """Parse one complete framed document and produce coordinate-anchored events."""

    def __init__(
        self,
        segment: bytes,
        doc_index: int,
        byte_base: int,
        char_base: int,
    ) -> None:
        self.data = segment
        self.doc_index = doc_index
        self.byte_base = byte_base
        self.char_base = char_base
        self.coordinates = ByteCharIndex(segment)
        self.parser = expat.ParserCreate(namespace_separator="|")
        self.stack: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.text_parts: list[str] = []
        self.text_start_rel: int | None = None
        self.text_bytes = 0
        self.in_cdata = False
        self.error_event: dict[str, Any] | None = None
        self.status = "complete"

        self.parser.StartElementHandler = self._start_element
        self.parser.EndElementHandler = self._end_element
        self.parser.CharacterDataHandler = self._character_data
        self.parser.StartCdataSectionHandler = self._start_cdata
        self.parser.EndCdataSectionHandler = self._end_cdata

    def _global_span(self, start_rel: int, end_rel: int) -> tuple[int, int, int, int]:
        byte_start = self.byte_base + start_rel
        byte_end = self.byte_base + end_rel
        char_start = self.char_base + self.coordinates.char_offset(start_rel)
        char_end = self.char_base + self.coordinates.char_offset(end_rel)
        return byte_start, byte_end, char_start, char_end

    def _path(self) -> str:
        return "/".join(entry["name"] for entry in self.stack)

    def _emit(self, event: dict[str, Any]) -> None:
        event["doc_index"] = self.doc_index
        event["doc_byte_start"] = self.byte_base
        self.events.append(event)

    def _flush_text(self) -> None:
        if self.text_start_rel is None:
            return
        text = "".join(self.text_parts)
        start_rel = self.text_start_rel
        end_rel = min(len(self.data), start_rel + max(1, self.text_bytes))
        byte_start, byte_end, char_start, char_end = self._global_span(start_rel, end_rel)
        self._emit(
            {
                "kind": "text",
                "path": self._path(),
                "byte_start": byte_start,
                "byte_end": byte_end,
                "char_start": char_start,
                "char_end": char_end,
                "text": text,
                "attrs": None,
                "error_code": None,
                "error_name": None,
            }
        )
        self.text_parts = []
        self.text_start_rel = None
        self.text_bytes = 0

    def _start_element(self, name: str, attrs: dict[str, str]) -> None:
        self._flush_text()
        start_rel = int(self.parser.CurrentByteIndex)
        end_rel = find_tag_end(self.data, start_rel)
        self_closing = end_rel >= 2 and self.data[end_rel - 2 : end_rel] == b"/>"
        path = f"{self._path()}/{name}" if self.stack else name
        byte_start, byte_end, char_start, char_end = self._global_span(start_rel, end_rel)
        self._emit(
            {
                "kind": "start",
                "path": path,
                "byte_start": byte_start,
                "byte_end": byte_end,
                "char_start": char_start,
                "char_end": char_end,
                "text": None,
                "attrs": dict(attrs),
                "error_code": None,
                "error_name": None,
            }
        )
        self.stack.append(
            {
                "name": name,
                "path": path,
                "start_rel": start_rel,
                "end_rel": end_rel,
                "self_closing": self_closing,
            }
        )

    def _end_element(self, name: str) -> None:
        self._flush_text()
        if self.stack and self.stack[-1]["name"] == name:
            entry = self.stack.pop()
        elif self.stack:
            entry = self.stack.pop()
        else:
            entry = {"name": name, "path": name, "start_rel": 0, "end_rel": len(self.data), "self_closing": False}

        if entry["self_closing"]:
            start_rel = entry["start_rel"]
            end_rel = entry["end_rel"]
        else:
            start_rel = int(self.parser.CurrentByteIndex)
            end_rel = find_tag_end(self.data, start_rel)
        byte_start, byte_end, char_start, char_end = self._global_span(start_rel, end_rel)
        self._emit(
            {
                "kind": "end",
                "path": entry["path"],
                "byte_start": byte_start,
                "byte_end": byte_end,
                "char_start": char_start,
                "char_end": char_end,
                "text": None,
                "attrs": None,
                "error_code": None,
                "error_name": None,
            }
        )

    def _character_data(self, text: str) -> None:
        if not self.stack:
            return
        if self.text_start_rel is None:
            self.text_start_rel = int(self.parser.CurrentByteIndex)
            self.text_bytes = 0
        self.text_parts.append(text)
        self.text_bytes += len(text.encode("utf-8"))

    def _start_cdata(self) -> None:
        self._flush_text()
        self.in_cdata = True
        start_rel = int(self.parser.CurrentByteIndex)
        end_rel = start_rel + len(b"<![CDATA[")
        byte_start, byte_end, char_start, char_end = self._global_span(start_rel, end_rel)
        self._emit(
            {
                "kind": "cdata_start",
                "path": self._path(),
                "byte_start": byte_start,
                "byte_end": byte_end,
                "char_start": char_start,
                "char_end": char_end,
                "text": None,
                "attrs": None,
                "error_code": None,
                "error_name": None,
            }
        )

    def _end_cdata(self) -> None:
        self._flush_text()
        self.in_cdata = False
        start_rel = int(self.parser.CurrentByteIndex)
        end_rel = start_rel + len(b"]]>")
        byte_start, byte_end, char_start, char_end = self._global_span(start_rel, end_rel)
        self._emit(
            {
                "kind": "cdata_end",
                "path": self._path(),
                "byte_start": byte_start,
                "byte_end": byte_end,
                "char_start": char_start,
                "char_end": char_end,
                "text": None,
                "attrs": None,
                "error_code": None,
                "error_name": None,
            }
        )

    def _error_event(self, error: expat.ExpatError) -> dict[str, Any]:
        anchor_rel = max(0, int(self.parser.CurrentByteIndex))
        anchor_rel = min(anchor_rel, len(self.data))
        end_rel = min(len(self.data), anchor_rel + 1)
        code = int(error.code)
        raw_name = expat.ErrorString(code) or "parse error"
        truncated_codes = {3, 5, 6, 20}
        if code in truncated_codes:
            self.status = "truncated"
            error_name = f"truncated: {raw_name}"
        else:
            self.status = "error"
            error_name = raw_name
        byte_start, byte_end, char_start, char_end = self._global_span(anchor_rel, end_rel)
        event = {
            "kind": "error",
            "path": self._path(),
            "byte_start": byte_start,
            "byte_end": byte_end,
            "char_start": char_start,
            "char_end": char_end,
            "text": None,
            "attrs": None,
            "error_code": code,
            "error_name": error_name,
        }
        self._emit(event)
        self.error_event = event
        return event

    def parse(self) -> DocumentResult:
        try:
            self.parser.Parse(self.data, True)
            self._flush_text()
        except expat.ExpatError as error:
            self._flush_text()
            self._error_event(error)
        return DocumentResult(
            events=self.events,
            status=self.status,
            error=self.error_event,
            event_count=len(self.events),
        )

    def close(self) -> None:
        """Release Expat callback references and break the parser/handler cycle."""

        if self.parser is not None:
            for handler_name in (
                "StartElementHandler",
                "EndElementHandler",
                "CharacterDataHandler",
                "StartCdataSectionHandler",
                "EndCdataSectionHandler",
            ):
                try:
                    setattr(self.parser, handler_name, None)
                except AttributeError:
                    pass
        self.parser = None  # type: ignore[assignment]
        self.stack.clear()
        self.text_parts.clear()


EventSink = Callable[[dict[str, Any]], None]
DocumentSink = Callable[[dict[str, Any]], None]


class StreamParser:
    """Feed arbitrary byte chunks and reconstruct ordered document events."""

    def __init__(
        self,
        coalesce_bytes: int = 65_536,
        event_sink: EventSink | None = None,
        document_sink: DocumentSink | None = None,
        collect_events: bool = False,
        collect_documents: bool = False,
    ) -> None:
        if coalesce_bytes < 1:
            raise ValueError("coalesce_bytes must be >= 1")
        self.coalesce_bytes = coalesce_bytes
        self.event_sink = event_sink
        self.document_sink = document_sink
        self.collect_events = collect_events
        self.collect_documents = collect_documents

        self.framer = DocumentFramer()
        self._inbox = bytearray()
        self.events: list[dict[str, Any]] = []
        self.documents: list[dict[str, Any]] = []
        self.seq = 0
        self.doc_count = 0
        self.total_bytes = 0
        self.char_offset = 0
        self.error_count = 0
        self.truncated_count = 0
        self.closed = False
        self.verdict = "empty_stream"
        self.final_status: str | None = None

    def _emit_event(self, event: dict[str, Any]) -> None:
        event["seq"] = self.seq
        self.seq += 1
        if self.collect_events:
            self.events.append(event)
        if self.event_sink is not None:
            self.event_sink(event)

    def _process_document(self, framed: FramedDocument, doc_index: int) -> dict[str, Any]:
        char_base = self.char_offset
        document_parser = DocumentEventParser(
            framed.segment,
            doc_index=doc_index,
            byte_base=framed.byte_start,
            char_base=char_base,
        )
        try:
            result = document_parser.parse()
        finally:
            document_parser.close()

        for event in result.events:
            self._emit_event(event)

        segment_chars = utf8_char_len(framed.segment)
        self.char_offset += segment_chars
        if result.error is not None and result.error.get("error_code") is not None:
            self.error_count += 1
        if result.status == "truncated":
            self.truncated_count += 1

        doc_record = {
            "doc_index": doc_index,
            "byte_start": framed.byte_start,
            "byte_end": framed.byte_start + len(framed.segment),
            "char_start": char_base,
            "char_end": char_base + segment_chars,
            "status": result.status,
            "event_count": result.event_count,
            "error": result.error,
            "final": framed.final,
            "whitespace_only": framed.whitespace_only,
        }
        if self.collect_documents:
            self.documents.append(doc_record)
        if self.document_sink is not None:
            self.document_sink(doc_record)
        self.final_status = result.status if framed.final else self.final_status
        return doc_record

    def _process_block(self, block: bytes) -> None:
        output = self.framer.feed(block)
        if output.skipped_prefix:
            self.char_offset += utf8_char_len(output.skipped_prefix)
        for framed in output.documents:
            doc_index = self.doc_count
            self.doc_count += 1
            self._process_document(framed, doc_index)

    def feed(self, chunk: bytes | bytearray | memoryview | int) -> None:
        if self.closed:
            raise RuntimeError("parser is closed")
        if isinstance(chunk, int):
            self.feed_byte(chunk)
            return
        data = bytes(chunk) if not isinstance(chunk, bytes) else chunk
        self.total_bytes += len(data)

        if self._inbox:
            self._inbox.extend(data)
            if len(self._inbox) >= self.coalesce_bytes:
                block = bytes(self._inbox)
                self._inbox.clear()
                self._process_block(block)
            return

        if self.coalesce_bytes == 1 or len(data) >= self.coalesce_bytes:
            self._process_block(data)
        else:
            self._inbox.extend(data)

    def feed_byte(self, value: int) -> None:
        if self.closed:
            raise RuntimeError("parser is closed")
        if not 0 <= value <= 255:
            raise ValueError("byte must be in 0..255")
        self.total_bytes += 1
        if self.coalesce_bytes == 1:
            self._process_block(bytes((value,)))
            return
        self._inbox.append(value)
        if len(self._inbox) >= self.coalesce_bytes:
            block = bytes(self._inbox)
            self._inbox.clear()
            self._process_block(block)

    def feed_byte_iterable(self, values: Iterable[int]) -> None:
        """Consume a byte-at-a-time source with fewer Python method calls.

        Semantically equivalent to calling :meth:`feed_byte` for every value;
        the internal coalescing window remains the configured block size.
        """

        if self.closed:
            raise RuntimeError("parser is closed")
        if self.coalesce_bytes == 1:
            block = bytearray()
            for value in values:
                self.total_bytes += 1
                block.append(value)
                self._process_block(bytes(block))
                block.clear()
            return

        inbox = self._inbox
        window = self.coalesce_bytes
        for value in values:
            if not 0 <= value <= 255:
                raise ValueError("byte must be in 0..255")
            self.total_bytes += 1
            inbox.append(value)
            if len(inbox) >= window:
                block = bytes(inbox)
                inbox.clear()
                self._process_block(block)

    def close(self) -> dict[str, Any]:
        if self.closed:
            return self.result_summary()
        if self._inbox:
            block = bytes(self._inbox)
            self._inbox.clear()
            self._process_block(block)

        final = self.framer.finish()
        if final is not None:
            if final.whitespace_only:
                self.char_offset += utf8_char_len(final.segment)
            else:
                doc_index = self.doc_count
                self.doc_count += 1
                self._process_document(final, doc_index)

        self.closed = True
        if self.doc_count == 0:
            self.verdict = "empty_stream"
        elif self.final_status == "truncated":
            self.verdict = "truncated_doc"
        elif self.doc_count == 1:
            self.verdict = "single_doc"
        else:
            self.verdict = "closed"
        return self.result_summary()

    def result_summary(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "total_bytes": self.total_bytes,
            "doc_count": self.doc_count,
            "event_count": self.seq,
            "error_count": self.error_count,
            "truncated_count": self.truncated_count,
            "char_offset": self.char_offset,
        }


def parse_bytes(
    data: bytes,
    coalesce_bytes: int = 65_536,
    *,
    collect_events: bool = True,
    collect_documents: bool = True,
) -> StreamParser:
    parser = StreamParser(
        coalesce_bytes=coalesce_bytes,
        collect_events=collect_events,
        collect_documents=collect_documents,
    )
    parser.feed(data)
    parser.close()
    return parser
