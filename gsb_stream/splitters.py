"""Deterministic split policies used by acceptance and stress runs."""

from __future__ import annotations

import random
from typing import Iterator


SPLIT_MODES = (
    "byte",
    "half-tag",
    "multibyte-interior",
    "document-boundary",
    "burst",
)


def _tag_cut_positions(data: bytes, stride: int) -> list[int]:
    positions: list[int] = []
    index = 0
    tag_number = 0
    length = len(data)
    while index < length:
        start = data.find(b"<", index)
        if start < 0:
            break
        if data.startswith(b"<!--", start):
            end = data.find(b"-->", start + 4)
            end = length if end < 0 else end + 3
        elif data.startswith(b"<![CDATA[", start):
            end = data.find(b"]]>", start + 9)
            end = length if end < 0 else end + 3
        else:
            quote: int | None = None
            cursor = start + 1
            while cursor < length:
                byte = data[cursor]
                if quote is None and byte in (ord('"'), ord("'")):
                    quote = byte
                elif quote is not None and byte == quote:
                    quote = None
                elif quote is None and byte == ord(">"):
                    cursor += 1
                    break
                cursor += 1
            end = cursor
        if tag_number % stride == 0:
            midpoint = start + (end - start) // 2
            if start < midpoint < length:
                positions.append(midpoint)
        tag_number += 1
        index = max(end, start + 1)
    return positions


def _multibyte_cut_positions(data: bytes, stride: int) -> list[int]:
    positions: list[int] = []
    index = 0
    character_number = 0
    length = len(data)
    while index < length:
        first = data[index]
        if first < 0x80:
            width = 1
        elif 0xC2 <= first <= 0xDF:
            width = 2
        elif 0xE0 <= first <= 0xEF:
            width = 3
        elif 0xF0 <= first <= 0xF4:
            width = 4
        else:
            width = 1
        if width > 1 and character_number % stride == 0:
            cut = index + 1
            if cut < min(length, index + width):
                positions.append(cut)
        character_number += 1
        index += width
    return positions


def _document_boundary_positions(data: bytes) -> list[int]:
    positions: list[int] = []
    separator = b"\x1e"
    start = 0
    while True:
        found = data.find(separator, start)
        if found < 0:
            break
        if found > 0:
            positions.extend((found - 1, found, found + 1))
        else:
            positions.append(found + 1)
        start = found + 1
    return sorted(set(position for position in positions if 0 < position < len(data)))


def _yield_by_positions(data: bytes, positions: list[int]) -> Iterator[bytes]:
    previous = 0
    for position in positions:
        if position <= previous or position >= len(data):
            continue
        yield data[previous:position]
        previous = position
    if previous < len(data):
        yield data[previous:]


def split_stream(
    data: bytes,
    mode: str,
    seed: int = 0,
    round_index: int = 0,
) -> Iterator[bytes]:
    """Yield deterministic chunks according to one of the five split policies."""

    if mode not in SPLIT_MODES:
        raise ValueError(f"unknown split mode: {mode}")

    if mode == "byte":
        for index in range(len(data)):
            yield data[index : index + 1]
        return

    if mode == "half-tag":
        stride = 1 + ((round_index + seed) % 3)
        yield from _yield_by_positions(
            data, _tag_cut_positions(data, stride=stride)
        )
        return

    if mode == "multibyte-interior":
        stride = 1 + ((round_index + seed) % 2)
        yield from _yield_by_positions(
            data, _multibyte_cut_positions(data, stride=stride)
        )
        return

    if mode == "document-boundary":
        yield from _yield_by_positions(data, _document_boundary_positions(data))
        return

    rng = random.Random((seed << 12) ^ (round_index * 0x5BD1E995))
    patterns = (
        (65536, 1),
        (131072, 3),
        (65536, 257),
        (32768, 7),
        (98304, 1024),
        (131072, 5),
    )
    long_size, short_size = patterns[(round_index + seed) % len(patterns)]
    use_long = bool((seed + round_index) % 2)
    offset = 0
    while offset < len(data):
        if use_long:
            size = long_size + rng.randint(-17, 17)
        else:
            size = short_size + rng.randint(0, 3)
        size = max(1, size)
        yield data[offset : offset + size]
        offset += size
        use_long = not use_long
