"""Dependency-free CRC32C (Castagnoli) implementation."""

from __future__ import annotations

_POLY = 0x82F63B78
_TABLE: list[int] = []
for _i in range(256):
    _crc = _i
    for _ in range(8):
        _crc = (_crc >> 1) ^ _POLY if _crc & 1 else _crc >> 1
    _TABLE.append(_crc & 0xFFFFFFFF)
del _i, _crc


def crc32c_update(crc: int, data: bytes) -> int:
    """Continue a CRC32C calculation.

    ``crc`` is a previously finalized CRC value (or 0 for a new calculation).
    """

    crc ^= 0xFFFFFFFF
    table = _TABLE
    for byte in data:
        crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc32c(data: bytes) -> int:
    return crc32c_update(0, data)

