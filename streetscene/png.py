"""Minimal dependency-free RGB PNG writer."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def write_rgb_png(path: str | Path, rgb: np.ndarray) -> None:
    array = np.asarray(rgb)
    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError("RGB image must have shape (height, width, 3)")
    height, width, _ = array.shape
    raw = b"".join(b"\x00" + array[row].tobytes() for row in range(height))
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = signature + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, level=9))
    payload += _chunk(b"IEND", b"")
    Path(path).write_bytes(payload)


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(
        ">I", zlib.crc32(kind + payload) & 0xFFFFFFFF
    )

