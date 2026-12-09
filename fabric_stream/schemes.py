"""Deterministic five-scheme chunk cutters used by acceptance and tests."""

from __future__ import annotations

import random
from collections.abc import Iterator

from .offsets import find_tag_end

SCHEME_NAMES = ("byte", "half_tag", "multibyte", "doc_boundary", "bursty")
SCHEME_LABELS = {
    "byte": "逐字节",
    "half_tag": "半标签",
    "multibyte": "多字节字符内部",
    "doc_boundary": "多文档交界",
    "bursty": "突发长短块",
}

EVENT_FIELDS = (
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


def _tag_spans(data: bytes) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    i = 0
    while True:
        start = data.find(b"<", i)
        if start < 0:
            break
        end = find_tag_end(data, start)
        spans.append((start, end))
        i = max(end, start + 1)
    return spans


def split_positions(data: bytes, scheme: str, seed: int = 20261209) -> list[int]:
    """Return sorted exclusive cut positions, always including 0 and len(data)."""

    length = len(data)
    if length == 0:
        return [0]
    cuts: set[int] = {0, length}

    if scheme == "whole":
        return [0, length]
    if scheme == "byte":
        return list(range(length + 1))

    if scheme == "half_tag":
        for start, end in _tag_spans(data):
            tag_length = end - start
            if tag_length >= 2:
                cuts.add(start + 1)
                cuts.add(start + max(1, tag_length // 2))
                cuts.add(end - 1)
        return sorted(cuts)

    if scheme == "multibyte":
        rng = random.Random(seed ^ 0x4D554C54)
        i = 0
        while i < length:
            byte = data[i]
            if byte < 0x80:
                i += 1
                continue
            if byte < 0xC0:
                i += 1
                continue
            width = 2 if byte < 0xE0 else 3 if byte < 0xF0 else 4
            inside = i + rng.randint(1, max(1, width - 1))
            cuts.add(min(inside, length))
            i += width
        return sorted(cuts)

    if scheme == "doc_boundary":
        marker = b"<?xml"
        pos = data.find(marker)
        while pos >= 0:
            cuts.update((pos, pos + 1, pos + 2, pos + 3, pos + 4, pos + 5))
            pos = data.find(marker, pos + 1)
        return sorted(cuts)

    if scheme == "bursty":
        rng = random.Random(seed ^ 0x42555253)
        pos = 0
        while pos < length:
            if rng.random() < 0.48:
                size = rng.randint(1, 2)
            else:
                size = rng.choice((64, 128, 512, 1024, 2048, 4096, rng.randint(64, 4096)))
            pos = min(length, pos + size)
            cuts.add(pos)
        return sorted(cuts)

    raise ValueError(f"unknown scheme: {scheme}")


def iter_scheme_chunks(
    data: bytes, scheme: str, seed: int = 20261209
) -> Iterator[bytes]:
    cuts = split_positions(data, scheme, seed)
    for left, right in zip(cuts, cuts[1:]):
        if right > left:
            yield data[left:right]


def scheme_chunks(data: bytes, scheme: str, seed: int = 20261209) -> list[bytes]:
    return list(iter_scheme_chunks(data, scheme, seed))
