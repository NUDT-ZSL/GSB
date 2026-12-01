"""Tiny deterministic PNG reader/writer built only from stdlib + zlib.

The writer emits no timestamp chunk and uses fixed compression settings so
that identical pixel arrays produce byte-identical PNG files.
"""

from __future__ import annotations

import struct
import zlib

import numpy as np


def _chunk(tag: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + tag + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))


def write_png(path: str, image: np.ndarray) -> None:
    """Write an HxWx3 uint8 RGB or HxW uint8 grayscale array as PNG."""
    arr = np.asarray(image)
    if arr.ndim == 2:
        height, width = arr.shape
        color_type = 0
        raw = arr.astype(np.uint8, copy=False)
        channels = 1
    elif arr.ndim == 3 and arr.shape[2] == 3:
        height, width, _ = arr.shape
        color_type = 2
        raw = np.ascontiguousarray(arr, dtype=np.uint8)
        channels = 3
    elif arr.ndim == 3 and arr.shape[2] == 4:
        height, width, _ = arr.shape
        color_type = 6
        raw = np.ascontiguousarray(arr, dtype=np.uint8)
        channels = 4
    else:
        raise ValueError(f"unsupported PNG image shape: {arr.shape}")

    # Add filter byte 0 at the start of every scanline.
    stride = width * channels
    filtered = np.empty((height, stride + 1), dtype=np.uint8)
    filtered[:, 0] = 0
    filtered[:, 1:] = raw.reshape(height, stride)
    compressed = zlib.compress(filtered.tobytes(), level=6, wbits=15)

    png = b"\x89PNG\r\n\x1a\n"
    png += _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8,
                                       color_type, 0, 0, 0))
    png += _chunk(b"IDAT", compressed)
    png += _chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(png)


def read_png(path: str) -> np.ndarray:
    """Minimal 8-bit RGB/RGBA/grayscale PNG reader (un-filtering supported)."""
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG file: {path}")
    pos = 8
    width = height = bit_depth = color_type = None
    idat = b""
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(
                ">IIBBBBB", payload)
        elif tag == b"IDAT":
            idat += payload
        elif tag == b"IEND":
            break
        pos += 12 + length
    if bit_depth != 8:
        raise ValueError(f"only 8-bit PNG supported, got depth {bit_depth}")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    raw = zlib.decompress(idat)
    stride = width * channels
    rows = []
    prev = np.zeros(stride, dtype=np.int16)
    offset = 0
    for _ in range(height):
        filt = raw[offset]
        offset += 1
        line = np.frombuffer(raw[offset:offset + stride], dtype=np.uint8).astype(np.int16)
        offset += stride
        if filt == 0:
            recon = line
        elif filt == 1:  # Sub
            recon = line.copy()
            for i in range(stride):
                left = recon[i - channels] if i >= channels else 0
                recon[i] = line[i] + left
        elif filt == 2:  # Up
            recon = line + prev
        elif filt == 3:  # Average
            recon = line.copy()
            for i in range(stride):
                left = recon[i - channels] if i >= channels else 0
                recon[i] = line[i] + (left + prev[i]) // 2
        elif filt == 4:  # Paeth
            recon = line.copy()
            for i in range(stride):
                left = recon[i - channels] if i >= channels else 0
                up = prev[i]
                ul = prev[i - channels] if i >= channels else 0
                pred = left + up - ul
                pa = abs(pred - left)
                pb = abs(pred - up)
                pc = abs(pred - ul)
                if pa <= pb and pa <= pc:
                    predictor = left
                elif pb <= pc:
                    predictor = up
                else:
                    predictor = ul
                recon[i] = line[i] + predictor
        else:
            raise ValueError(f"unsupported PNG filter {filt}")
        recon = np.clip(recon, 0, 255).astype(np.uint8)
        rows.append(recon)
        prev = recon.astype(np.int16)
    image = np.stack(rows, axis=0).reshape(height, width, channels)
    if channels == 1:
        return image[..., 0]
    if channels == 2:
        return image[..., :2]
    return image[:, :, :3]
