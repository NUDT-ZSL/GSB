"""Small UTF-8 incremental decoder and streaming JSON depth scanner.

The implementation uses only the standard library and keeps explicit pending
byte state.  This lets the kernel split Chinese UTF-8 sequences at arbitrary
byte offsets while still classifying the exact nesting depth at cancellation.
"""

from __future__ import annotations


class IncrementalUtf8:
    """Decode complete UTF-8 sequences from repeated byte fragments."""

    __slots__ = ("_pending",)

    def __init__(self) -> None:
        self._pending = bytearray()

    def feed(self, data: bytes | bytearray | memoryview) -> str:
        self._pending.extend(data)
        decoded: list[str] = []
        offset = 0
        size = len(self._pending)

        while offset < size:
            first = self._pending[offset]
            if first < 0x80:
                sequence_length = 1
            elif 0xC2 <= first <= 0xDF:
                sequence_length = 2
            elif 0xE0 <= first <= 0xEF:
                sequence_length = 3
            elif 0xF0 <= first <= 0xF4:
                sequence_length = 4
            else:
                raise UnicodeDecodeError(
                    "utf-8", bytes(self._pending), offset, offset + 1, "invalid leading byte"
                )

            if offset + sequence_length > size:
                break

            chunk = bytes(self._pending[offset : offset + sequence_length])
            decoded.append(chunk.decode("utf-8"))
            offset += sequence_length

        if offset:
            del self._pending[:offset]
        return "".join(decoded)

    @property
    def pending_bytes(self) -> int:
        return len(self._pending)

    def reset(self) -> None:
        self._pending.clear()


class JsonDepthScanner:
    """Track JSON container depth across arbitrarily split text chunks."""

    __slots__ = ("stack", "in_string", "escaped", "max_depth")

    def __init__(self) -> None:
        self.stack: list[str] = []
        self.in_string = False
        self.escaped = False
        self.max_depth = 0

    def feed(self, text: str) -> None:
        for char in text:
            if self.in_string:
                if self.escaped:
                    self.escaped = False
                elif char == "\\":
                    self.escaped = True
                elif char == '"':
                    self.in_string = False
                continue

            if char == '"':
                self.in_string = True
            elif char in "{[":
                self.stack.append(char)
                self.max_depth = max(self.max_depth, len(self.stack))
            elif char in "}]" and self.stack:
                self.stack.pop()

    @property
    def depth(self) -> int:
        return len(self.stack)

    @property
    def path(self) -> list[str]:
        return ["object" if token == "{" else "array" for token in self.stack]


def scan_bytes_prefix(data: bytes) -> tuple[int, list[str]]:
    decoder = IncrementalUtf8()
    scanner = JsonDepthScanner()
    text = decoder.feed(data)
    scanner.feed(text)
    return scanner.depth, scanner.path
