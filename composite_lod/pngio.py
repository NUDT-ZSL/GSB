from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, image: np.ndarray) -> None:
    """Write an 8-bit RGB or RGBA PNG using only the standard library."""
    array = np.asarray(image)
    if array.dtype != np.uint8:
        array = np.clip(np.round(array), 0, 255).astype(np.uint8)
    if array.ndim != 3 or array.shape[2] not in (3, 4):
        raise ValueError("PNG image must have shape (height, width, 3 or 4)")

    height, width, channels = array.shape
    color_type = 2 if channels == 3 else 6
    raw_rows = [b"\x00" + array[row].tobytes() for row in range(height)]
    raw = b"".join(raw_rows)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.pngtmp")
    temporary.write_bytes(png)
    temporary.replace(path)


def read_png(path: str | Path) -> np.ndarray:
    """Minimal PNG reader for the RGB/RGBA images produced by this kernel."""
    data = Path(path).read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"not a PNG file: {path}")

    offset = 8
    width = height = bit_depth = color_type = None
    idat = bytearray()
    while offset < len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        chunk_data = data[offset + 8 : offset + 8 + length]
        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(
                ">IIBBBBB", chunk_data
            )
        elif chunk_type == b"IDAT":
            idat.extend(chunk_data)
        elif chunk_type == b"IEND":
            break
        offset += 12 + length

    if bit_depth != 8 or color_type not in (2, 6):
        raise ValueError("only 8-bit RGB/RGBA PNG is supported")
    channels = 3 if color_type == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    pixels = np.zeros((height, width, channels), dtype=np.uint8)
    previous = np.zeros(stride, dtype=np.int16)
    pos = 0
    for row in range(height):
        filter_type = raw[pos]
        pos += 1
        line = np.frombuffer(raw[pos : pos + stride], dtype=np.uint8).astype(np.int16)
        pos += stride
        if filter_type == 0:
            reconstructed = line
        elif filter_type == 1:
            reconstructed = line.copy()
            for x in range(channels, stride):
                reconstructed[x] += reconstructed[x - channels]
        elif filter_type == 2:
            reconstructed = line + previous
        elif filter_type == 3:
            reconstructed = line.copy()
            for x in range(stride):
                left = reconstructed[x - channels] if x >= channels else 0
                reconstructed[x] += (left + previous[x]) // 2
        elif filter_type == 4:
            reconstructed = line.copy()
            for x in range(stride):
                left = reconstructed[x - channels] if x >= channels else 0
                up = previous[x]
                up_left = previous[x - channels] if x >= channels else 0
                predictor = left + up - up_left
                p = abs(line[x] - predictor)
                # Paeth predictor is applied to the reconstructed residual.
                # The line values above are residual bytes; reconstruct below.
                raise RuntimeError("Paeth PNG decoding is not needed by this kernel")
        else:
            raise ValueError(f"unsupported PNG filter {filter_type}")
        reconstructed = np.mod(reconstructed, 256).astype(np.uint8)
        pixels[row] = reconstructed.reshape(width, channels)
        previous = reconstructed.astype(np.int16)
    return pixels
