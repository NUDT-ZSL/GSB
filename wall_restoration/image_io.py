from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Mapping

import numpy as np


def write_png(path: str | Path, rgb: np.ndarray) -> None:
    array = np.asarray(rgb)
    if array.ndim == 2:
        values = np.clip(np.rint(array), 0, 255).astype(np.uint8)
        color_type = 0
    elif array.ndim == 3 and array.shape[2] == 3:
        values = np.clip(np.rint(array), 0, 255).astype(np.uint8)
        color_type = 2
    else:
        raise ValueError("PNG writer expects an HxW grayscale or HxWx3 RGB array.")
    height, width = values.shape[:2]
    scanlines = b"".join(b"\x00" + values[row].tobytes() for row in range(height))
    payload = zlib.compress(scanlines, level=9)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", payload) + chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def _paeth_predictor(left: int, up: int, upper_left: int) -> int:
    estimate = left + up - upper_left
    left_distance = abs(estimate - left)
    up_distance = abs(estimate - up)
    diagonal_distance = abs(estimate - upper_left)
    if left_distance <= up_distance and left_distance <= diagonal_distance:
        return left
    if up_distance <= diagonal_distance:
        return up
    return upper_left


def read_png(path: str | Path) -> np.ndarray:
    data = Path(path).read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Not a PNG file: {path}")
    offset = 8
    width = height = bit_depth = color_type = 0
    compressed_parts: list[bytes] = []
    while offset < len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        body = data[offset + 8 : offset + 8 + length]
        offset += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", body[:10])
            if bit_depth != 8 or color_type not in (0, 2, 6):
                raise ValueError("Only 8-bit grayscale, RGB and RGBA PNG files are supported.")
        elif kind == b"IDAT":
            compressed_parts.append(body)
        elif kind == b"IEND":
            break
    scanlines = zlib.decompress(b"".join(compressed_parts))
    channels = {0: 1, 2: 3, 6: 4}[color_type]
    stride = width * channels
    rows = np.zeros((height, stride), dtype=np.uint8)
    position = 0
    for row in range(height):
        filter_type = scanlines[position]
        position += 1
        raw = np.frombuffer(scanlines[position : position + stride], dtype=np.uint8).astype(np.int16)
        position += stride
        reconstructed = np.zeros(stride, dtype=np.int16)
        for index in range(stride):
            left = int(reconstructed[index - channels]) if index >= channels else 0
            up = int(rows[row - 1, index]) if row > 0 else 0
            upper_left = int(rows[row - 1, index - channels]) if row > 0 and index >= channels else 0
            if filter_type == 0:
                predictor = 0
            elif filter_type == 1:
                predictor = left
            elif filter_type == 2:
                predictor = up
            elif filter_type == 3:
                predictor = (left + up) // 2
            elif filter_type == 4:
                predictor = _paeth_predictor(left, up, upper_left)
            else:
                raise ValueError(f"Unsupported PNG filter type {filter_type}.")
            reconstructed[index] = (int(raw[index]) + predictor) & 0xFF
        rows[row] = reconstructed.astype(np.uint8)
    values = rows.reshape(height, width, channels)
    if color_type == 0:
        return values[..., 0].copy()
    return values[..., :3].copy()


def read_array(path: str | Path) -> np.ndarray:
    source = Path(path)
    if source.suffix.lower() == ".npy":
        return np.load(source, allow_pickle=False)
    if source.suffix.lower() == ".png":
        return read_png(source)
    raise ValueError(f"Unsupported array format: {source.suffix}")


def write_label_png(
    path: str | Path,
    labels: np.ndarray,
    colors: Mapping[int, tuple[int, int, int]],
) -> None:
    label_array = np.asarray(labels)
    rgb = np.zeros((*label_array.shape, 3), dtype=np.uint8)
    for label, color in colors.items():
        rgb[label_array == label] = color
    write_png(path, rgb)
