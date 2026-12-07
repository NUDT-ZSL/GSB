"""Minimal deterministic 8-bit RGB PNG encoder (stdlib only)."""

import struct
import zlib

import numpy as np


def to_8bit(rgb, mask):
    """Normalise a float image by the 99.5 percentile of masked pixels."""
    vals = rgb[mask]
    scale = np.percentile(vals, 99.5) if vals.size else 1.0
    out = np.clip(rgb / max(scale, 1e-9), 0.0, 1.0)
    return np.round(out * 255.0).astype(np.uint8)


def png_bytes(rgb8):
    h, w, _ = rgb8.shape
    raw = b"".join(b"\x00" + rgb8[i].tobytes() for i in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b""))
