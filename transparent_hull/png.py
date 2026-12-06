"""Small dependency-free RGB PNG writer."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, rgb_u8: np.ndarray) -> None:
    arr = np.asarray(rgb_u8)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("PNG input must be HxWx3")
    arr = arr.astype(np.uint8, copy=False)
    height, width, _ = arr.shape
    scanlines = bytearray()
    for row in arr:
        scanlines.extend(b"\x00")
        scanlines.extend(row.reshape(-1).tobytes())
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n"
    payload += _chunk(b"IHDR", ihdr)
    payload += _chunk(b"IDAT", zlib.compress(bytes(scanlines), level=6))
    payload += _chunk(b"IEND", b"")
    Path(path).write_bytes(payload)
