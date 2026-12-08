"""Incremental XML page extraction used by both delivery and reference paths."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable
from xml.parsers import expat

from .model import PagePayload, XmlNode, page_id_from_node


PAGE_TAG = "page"
ROOT_TAG = "repair-document"


@dataclass(frozen=True)
class XmlError:
    code: int
    message: str
    line: int
    column: int
    byte_offset: int
    absolute_byte: int

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "line": self.line,
            "column": self.column,
            "byte_offset": self.byte_offset,
            "absolute_byte": self.absolute_byte,
        }


@dataclass(frozen=True)
class ExtractedPage:
    payload: PagePayload
    closed_at: int


PageCallback = Callable[[ExtractedPage], None]


class XmlPageExtractor:
    """Extract complete page subtrees from one standalone XML document.

    ``start_byte`` is the absolute stream offset of the first document byte.
    Expat reports byte indexes relative to this document, so absolute positions
    are obtained by adding ``start_byte``.
    """

    def __init__(
        self, start_byte: int, on_page: PageCallback | None = None
    ) -> None:
        self.start_byte = start_byte
        self.on_page = on_page
        self.fed_end_byte = start_byte
        self.root_name: str | None = None
        self.root_attrs: dict[str, str] = {}
        self.root_closed_at: int | None = None
        self.error: XmlError | None = None
        self._page_index = 0
        self._capture_stack: list[XmlNode] | None = None
        self._parser = self._make_parser()

    def _make_parser(self) -> expat.xmlparser:
        parser = expat.ParserCreate()
        parser.StartElementHandler = self._start_element
        parser.EndElementHandler = self._end_element
        parser.CharacterDataHandler = self._characters
        parser.buffer_text = True
        try:
            parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        except AttributeError:
            pass
        return parser

    def _start_element(self, name: str, attrs: dict[str, str]) -> None:
        if self.root_name is None:
            self.root_name = name
            self.root_attrs = dict(attrs)

        node = XmlNode(name, dict(attrs))
        if self._capture_stack is None:
            if name == PAGE_TAG:
                self._capture_stack = [node]
            return
        self._capture_stack[-1].add_child(node)
        self._capture_stack.append(node)

    def _end_element(self, name: str) -> None:
        if self._capture_stack is None:
            if self.root_name == name and self._parser.CurrentByteIndex >= 0:
                self.root_closed_at = (
                    self.start_byte
                    + self._parser.CurrentByteIndex
                    + len(f"</{name}>")
                )
            return

        node = self._capture_stack.pop()
        if self._capture_stack:
            return

        close_start = self._parser.CurrentByteIndex
        if close_start < 0:
            closed_at = self.fed_end_byte
        else:
            closed_at = self.start_byte + close_start + len(f"</{name}>")
        page_id = page_id_from_node(node.to_dict(), self._page_index)
        payload = PagePayload(page_id=page_id, node=node.to_dict())
        self._page_index += 1
        self._capture_stack = None
        if self.on_page is not None:
            self.on_page(ExtractedPage(payload=payload, closed_at=closed_at))

    def _characters(self, value: str) -> None:
        if self._capture_stack is not None:
            self._capture_stack[-1].add_text(value)

    def feed(self, data: bytes) -> bool:
        """Feed document bytes.

        Returns ``True`` when the parser accepted the bytes, ``False`` when a
        syntax error was encountered.  Pages completed before the error remain
        delivered.
        """

        if self.error is not None:
            return False
        try:
            self._parser.Parse(data, False)
        except expat.ExpatError as exc:
            self._record_error(exc)
            return False
        finally:
            self.fed_end_byte += len(data)
        return True

    def finish(self) -> bool:
        if self.error is not None:
            return False
        try:
            self._parser.Parse(b"", True)
        except expat.ExpatError as exc:
            self._record_error(exc, fallback_byte=self.fed_end_byte)
            return False
        return True

    def _record_error(self, exc: expat.ExpatError, fallback_byte: int | None = None) -> None:
        error_index = getattr(self._parser, "ErrorByteIndex", -1)
        if error_index is None or error_index < 0:
            relative = 0 if fallback_byte is None else fallback_byte - self.start_byte
        else:
            relative = error_index
        absolute = self.start_byte + relative
        self.error = XmlError(
            code=getattr(getattr(exc, "code", None), "__int__", lambda: -1)(),
            message=str(exc),
            line=int(getattr(exc, "lineno", 0) or 0),
            column=int(getattr(exc, "offset", 0) or 0),
            byte_offset=relative,
            absolute_byte=absolute,
        )

    @property
    def accepted(self) -> bool:
        return self.error is None and self.root_closed_at is not None

    @property
    def structurally_valid_root(self) -> bool:
        return self.root_name == ROOT_TAG
