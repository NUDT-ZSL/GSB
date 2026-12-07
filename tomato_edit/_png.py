"""Small dependency-free, deterministic PNG codec.

Only 8-bit non-interlaced grayscale/RGB/RGBA images are supported.  The
encoder always uses filter type 0 and a fixed zlib level so the same array
produces byte-identical files.  The decoder accepts the standard PNG filters
so it can also read files produced elsewhere.
"""

from __future__ import annotations

import struct
import zlib
from typing import Final

import numpy as np

_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_ZLIB_LEVEL: Final = 6


class PNGError(ValueError):
    pass


def _chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return (
        struct.pack(">I", len(payload))
        + body
        + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    )


def encode_png(array: np.ndarray) -> bytes:
    """Encode a uint8 grayscale/RGB/RGBA array as a deterministic PNG."""

    arr = np.asarray(array)
    if arr.dtype != np.uint8:
        arr = np.clip(np.rint(arr), 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        color_type, channels = 0, 1
        height, width = arr.shape
    elif arr.ndim == 3 and arr.shape[2] in (3, 4):
        channels = int(arr.shape[2])
        color_type = 2 if channels == 3 else 6
        height, width = arr.shape[:2]
    else:
        raise PNGError(f"unsupported image shape: {arr.shape}")

    arr = np.ascontiguousarray(arr)
    width_bytes = width * channels
    scanlines = bytearray()
    for row in arr.reshape(height, width_bytes):
        scanlines.append(0)
        scanlines.extend(row.tobytes())

    ihdr = struct.pack(
        ">IIBBBBB", width, height, 8, color_type, 0, 0, 0
    )
    compressed = zlib.compress(bytes(scanlines), level=_ZLIB_LEVEL)
    return (
        _SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", compressed)
        + _chunk(b"IEND", b"")
    )


def decode_png(data: bytes) -> np.ndarray:
    """Decode an 8-bit non-interlaced PNG into a uint8 NumPy array."""

    if not data.startswith(_SIGNATURE):
        raise PNGError("not a PNG file")
    pos = len(_SIGNATURE)
    ihdr = None
    idat = bytearray()
    while pos < len(data):
        if pos + 8 > len(data):
            raise PNGError("truncated PNG chunk header")
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        kind = data[pos + 4 : pos + 8]
        payload = data[pos + 8 : pos + 8 + length]
        if len(payload) != length:
            raise PNGError("truncated PNG chunk")
        crc_pos = pos + 8 + length
        if crc_pos + 4 > len(data):
            raise PNGError("truncated PNG CRC")
        expected = struct.unpack(">I", data[crc_pos : crc_pos + 4])[0]
        actual = zlib.crc32(kind + payload) & 0xFFFFFFFF
        if actual != expected:
            raise PNGError(f"bad CRC for {kind!r}")
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            idat.extend(payload)
        elif kind == b"IEND":
            break
        pos = crc_pos + 4

    if ihdr is None:
        raise PNGError("missing IHDR")
    width, height, bit_depth, color_type, compression, filt, interlace = ihdr
    if bit_depth != 8 or compression != 0 or filt != 0 or interlace != 0:
        raise PNGError("only 8-bit non-interlaced PNG is supported")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise PNGError(f"unsupported PNG color type: {color_type}")

    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    expected_size = height * (stride + 1)
    if len(raw) != expected_size:
        raise PNGError(
            f"unexpected scanline size: got {len(raw)}, expected {expected_size}"
        )

    out = np.empty((height, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.uint8)
    offset = 0
    for y in range(height):
        filter_type = raw[offset]
        offset += 1
        cur = np.frombuffer(raw, dtype=np.uint8, count=stride, offset=offset).copy()
        offset += stride
        if filter_type == 0:
            pass
        elif filter_type == 1:
            for x in range(channels, stride):
                cur[x] = (int(cur[x]) + int(cur[x - channels])) & 0xFF
        elif filter_type == 2:
            cur = (cur.astype(np.uint16) + prev).astype(np.uint8)
        elif filter_type == 3:
            for x in range(stride):
                left = int(cur[x - channels]) if x >= channels else 0
                cur[x] = (int(cur[x]) + ((left + int(prev[x])) >> 1)) & 0xFF
        elif filter_type == 4:
            for x in range(stride):
                a = int(cur[x - channels]) if x >= channels else 0
                b = int(prev[x])
                c = int(prev[x - channels]) if x >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                predictor = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[x] = (int(cur[x]) + predictor) & 0xFF
        else:
            raise PNGError(f"unsupported PNG filter type: {filter_type}")
        out[y] = cur
        prev = cur

    pixels = out.reshape(height, width, channels)
    if channels == 1:
        return pixels[:, :, 0].copy()
    return pixels.copy()
