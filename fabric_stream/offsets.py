"""Stable UTF-8 byte-offset to Unicode-character-offset mapping.

The parser works on original byte ranges.  Event offsets are always anchored to
the original stream and are never transformed by chunk boundaries.  This module
builds a small boundary map for one framed document segment; generated documents
are intentionally small, while the streaming parser never retains a whole
100 MB batch.
"""

from __future__ import annotations


def utf8_char_len(data: bytes | bytearray | memoryview) -> int:
    """Return the number of Unicode scalar characters represented by UTF-8 bytes."""

    count = 0
    i = 0
    length = len(data)
    while i < length:
        byte = data[i]
        if byte < 0x80:
            count += 1
            i += 1
        elif byte < 0xC0:
            # A continuation byte at a sequence start is invalid.  Count it as
            # one replacement-like byte position; normal corpus never reaches it.
            count += 1
            i += 1
        elif byte < 0xE0:
            count += 1
            i += 2
        elif byte < 0xF0:
            count += 1
            i += 3
        else:
            count += 1
            i += 4
    return count


class ByteCharIndex:
    """Map byte offsets in one contiguous UTF-8 segment to character offsets."""

    __slots__ = ("data", "char_at_byte", "char_count")

    def __init__(self, data: bytes | bytearray | memoryview):
        self.data = bytes(data)
        length = len(self.data)
        char_at_byte = [0] * (length + 1)
        char_count = 0
        for i, byte in enumerate(self.data):
            char_at_byte[i] = char_count
            if byte < 0x80 or byte >= 0xC0:
                # Start byte of an ASCII or multibyte sequence introduces one
                # character.  Continuation bytes keep the preceding index.
                char_count += 1
        char_at_byte[length] = char_count
        self.char_at_byte = char_at_byte
        self.char_count = char_count

    def char_offset(self, byte_offset: int) -> int:
        if byte_offset < 0:
            return 0
        if byte_offset >= len(self.char_at_byte):
            return self.char_count
        return self.char_at_byte[byte_offset]

    def span(self, byte_start: int, byte_end: int) -> tuple[int, int]:
        return self.char_offset(byte_start), self.char_offset(byte_end)


def find_tag_end(data: bytes, start: int) -> int:
    """Return the exclusive end offset of the tag beginning at ``data[start]``.

    Attribute values may contain ``>``; quotes are respected.  The scanner is
    only used for precise event ranges and falls back to the next ``>``.
    """

    if start < 0 or start >= len(data) or data[start] != 0x3C:  # '<'
        return min(start + 1, len(data))
    quote = 0
    i = start + 1
    while i < len(data):
        byte = data[i]
        if quote:
            if byte == quote:
                quote = 0
        elif byte == 0x22 or byte == 0x27:  # " or '
            quote = byte
        elif byte == 0x3E:  # '>'
            return i + 1
        i += 1
    return len(data)
