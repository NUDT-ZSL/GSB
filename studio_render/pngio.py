"""Minimal dependency-free PNG writer (8-bit RGB, zlib from stdlib)."""

from __future__ import annotations

import struct
import zlib

import numpy as np


def _chunk(tag: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + tag + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))


def write_png(path: str, rgb: np.ndarray) -> None:
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("write_png expects an H x W x 3 uint8 array")
    height, width = rgb.shape[:2]
    raw = np.empty((height, width * 3 + 1), dtype=np.uint8)
    raw[:, 0] = 0  # filter type 0 for every scanline
    raw[:, 1:] = rgb.reshape(height, width * 3)
    png = b"\x89PNG\r\n\x1a\n"
    png += _chunk(b"IHDR", struct.pack(
        ">IIBBBBB", width, height, 8, 2, 0, 0, 0
    ))
    png += _chunk(b"IDAT", zlib.compress(raw.tobytes(), level=6))
    png += _chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(png)
