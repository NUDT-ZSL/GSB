"""Checksum algorithms and integer codecs.

Checksums intentionally cover the whole page (or record) with the checksum
field zeroed. This makes the stored checksum independent of its own bytes and
allows a page definition to move the checksum storage location.
"""

from __future__ import annotations

import zlib
from typing import Callable


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def adler32(data: bytes) -> int:
    return zlib.adler32(data) & 0xFFFFFFFF


def fnv1a32(data: bytes) -> int:
    value = 0x811C9DC5
    for byte in data:
        value ^= byte
        value = (value * 0x01000193) & 0xFFFFFFFF
    return value


def sum32(data: bytes) -> int:
    return sum(data) & 0xFFFFFFFF


ALGORITHMS: dict[str, Callable[[bytes], int]] = {
    "crc32": crc32,
    "adler32": adler32,
    "fnv1a32": fnv1a32,
    "sum32": sum32,
}


def encode_uint(value: int, length: int, byteorder: str = "big") -> bytes:
    if length < 1:
        raise ValueError("integer length must be positive")
    upper = 1 << (length * 8)
    if value < 0 or value >= upper:
        raise ValueError(f"value {value} does not fit in {length} bytes")
    return value.to_bytes(length, byteorder)


def decode_uint(data: bytes, offset: int, length: int, byteorder: str = "big") -> int:
    chunk = data[offset : offset + length]
    if len(chunk) != length:
        raise ValueError("integer field extends beyond available bytes")
    return int.from_bytes(chunk, byteorder)


def checksum_value(
    data: bytes,
    algorithm: str,
    checksum_offset: int,
    checksum_length: int,
) -> int:
    algorithm = algorithm.lower() if isinstance(algorithm, str) else algorithm
    if algorithm not in ALGORITHMS:
        raise ValueError(f"unknown checksum algorithm: {algorithm}")
    mutable = bytearray(data)
    end = checksum_offset + checksum_length
    if checksum_offset < 0 or end > len(mutable):
        raise ValueError("checksum storage range is outside the data")
    mutable[checksum_offset:end] = b"\x00" * checksum_length
    return ALGORITHMS[algorithm](bytes(mutable))


def checksum_bytes(
    data: bytes,
    algorithm: str,
    checksum_offset: int,
    checksum_length: int,
    byteorder: str = "big",
) -> bytes:
    value = checksum_value(data, algorithm, checksum_offset, checksum_length)
    return encode_uint(value, checksum_length, byteorder)


def checksum_display(value: int, length: int = 4) -> str:
    return f"0x{value:0{length * 2}x}"

