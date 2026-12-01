"""Small pure-NumPy PNG reader/writer for deterministic local samples.

Only 8-bit grayscale, RGB and RGBA PNGs are supported. This deliberately avoids
Pillow/OpenCV so the visual path has no image-library dependency.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np

from .errors import BusinessError, business_error


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def write_png(path: str | Path, image: np.ndarray) -> None:
    array = np.asarray(image)
    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)
    if array.ndim == 2:
        color_type, channels = 0, 1
        pixels = array[:, :, None]
    elif array.ndim == 3 and array.shape[2] in (3, 4):
        channels = int(array.shape[2])
        color_type = 2 if channels == 3 else 6
        pixels = array
    else:
        raise ValueError("image must be HxW, HxWx3 or HxWx4")

    height, width = pixels.shape[:2]
    raw_rows = []
    for row in range(height):
        raw_rows.append(b"\x00" + pixels[row].reshape(-1).tobytes())
    payload = zlib.compress(b"".join(raw_rows), level=9)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    chunks = [
        _chunk(b"IHDR", ihdr),
        _chunk(b"IDAT", payload),
        _chunk(b"IEND", b""),
    ]
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(PNG_SIGNATURE + b"".join(chunks))


def read_png(path: str | Path) -> np.ndarray:
    source = Path(path)
    if not source.exists():
        raise business_error(
            "E_SCREENSHOT_NOT_FOUND",
            path=str(source),
        )
    try:
        payload = source.read_bytes()
        if not payload.startswith(PNG_SIGNATURE):
            raise ValueError("missing PNG signature")
        chunks = _read_chunks(payload[len(PNG_SIGNATURE) :])
        ihdr = next(data for kind, data in chunks if kind == b"IHDR")
        width, height, depth, color_type, compression, filter_method, interlace = (
            struct.unpack(">IIBBBBB", ihdr)
        )
        if depth != 8 or interlace != 0 or compression != 0 or filter_method != 0:
            raise ValueError("unsupported PNG bit depth/interlace/method")
        if color_type not in (0, 2, 4, 6):
            raise ValueError("unsupported PNG color type")
        channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
        idat = b"".join(data for kind, data in chunks if kind == b"IDAT")
        decompressed = zlib.decompress(idat)
        byte_width = width * channels
        needed = (byte_width + 1) * height
        if len(decompressed) < needed:
            raise ValueError("truncated PNG scanlines")
        rows = np.frombuffer(decompressed[:needed], dtype=np.uint8).reshape(
            height, byte_width + 1
        )
        pixels = _unfilter_rows(rows, channels, byte_width)
        if channels == 1:
            return pixels.reshape(height, width)
        if channels == 2:
            return pixels.reshape(height, width, 2)[:, :, :1]
        return pixels.reshape(height, width, channels)[:, :, :3]
    except BusinessError:
        raise
    except Exception as exc:
        raise business_error(
            "E_SCREENSHOT_DECODE",
            path=str(source),
            reason=str(exc),
        ) from exc


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(
        ">I", zlib.crc32(kind + data) & 0xFFFFFFFF
    )


def _read_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    chunks: list[tuple[bytes, bytes]] = []
    offset = 0
    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        content = data[offset + 8 : offset + 8 + length]
        expected_crc = struct.unpack(
            ">I", data[offset + 8 + length : offset + 12 + length]
        )[0]
        actual_crc = zlib.crc32(kind + content) & 0xFFFFFFFF
        if expected_crc != actual_crc:
            raise ValueError(f"bad CRC for chunk {kind!r}")
        chunks.append((kind, content))
        offset += 12 + length
        if kind == b"IEND":
            break
    return chunks


def _unfilter_rows(
    rows: np.ndarray, channels: int, byte_width: int
) -> np.ndarray:
    output = np.zeros((rows.shape[0], byte_width), dtype=np.uint8)
    previous = np.zeros(byte_width, dtype=np.int16)
    for row_index, row in enumerate(rows):
        filter_type = int(row[0])
        scan = row[1:].astype(np.int16)
        reconstructed = np.zeros(byte_width, dtype=np.int16)
        for index in range(byte_width):
            left = reconstructed[index - channels] if index >= channels else 0
            up = previous[index]
            upper_left = (
                previous[index - channels] if index >= channels else 0
            )
            if filter_type == 0:
                predictor = 0
            elif filter_type == 1:
                predictor = left
            elif filter_type == 2:
                predictor = up
            elif filter_type == 3:
                predictor = (left + up) // 2
            elif filter_type == 4:
                predictor = _paeth(left, up, upper_left)
            else:
                raise ValueError(f"unsupported PNG filter {filter_type}")
            reconstructed[index] = (scan[index] + predictor) & 0xFF
        output[row_index] = reconstructed.astype(np.uint8)
        previous = reconstructed
    return output


def _paeth(left: int, up: int, upper_left: int) -> int:
    estimate = left + up - upper_left
    left_distance = abs(estimate - left)
    up_distance = abs(estimate - up)
    upper_left_distance = abs(estimate - upper_left)
    if left_distance <= up_distance and left_distance <= upper_left_distance:
        return left
    if up_distance <= upper_left_distance:
        return up
    return upper_left
