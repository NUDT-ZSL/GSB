"""Small, dependency-light raster helpers used by generation and processing."""

from __future__ import annotations

import binascii
import struct
import zlib
from pathlib import Path

import numpy as np


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png(path: Path | str, image: np.ndarray) -> None:
    """Write a grayscale or RGB uint8 image without Pillow."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(image)
    if array.dtype != np.uint8:
        if np.issubdtype(array.dtype, np.floating) and np.nanmax(array) <= 1.0:
            array = np.clip(np.rint(array * 255.0), 0, 255).astype(np.uint8)
        else:
            array = np.clip(np.rint(array), 0, 255).astype(np.uint8)
    if array.ndim == 2:
        height, width = array.shape
        color_type = 0
        rows = array
    elif array.ndim == 3 and array.shape[2] in (3, 4):
        height, width = array.shape[:2]
        color_type = 2 if array.shape[2] == 3 else 6
        rows = array
    else:
        raise ValueError("image must be HxW, HxWx3, or HxWx4")

    raw = bytearray()
    for row in rows:
        raw.append(0)
        raw.extend(row.tobytes())
    ihdr = struct.pack(
        ">IIBBBBB", width, height, 8, color_type, 0, 0, 0
    )
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(payload)


def read_png(path: Path | str) -> np.ndarray:
    """Read the non-interlaced 8-bit PNGs emitted by :func:`write_png`."""

    payload = Path(path).read_bytes()
    if payload[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    offset = 8
    width = height = color_type = bit_depth = None
    compressed = bytearray()
    while offset < len(payload):
        length = struct.unpack(">I", payload[offset : offset + 4])[0]
        kind = payload[offset + 4 : offset + 8]
        body = payload[offset + 8 : offset + 8 + length]
        offset += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", body
            )
            if bit_depth != 8 or comp != 0 or filt != 0 or interlace != 0:
                raise ValueError("unsupported PNG encoding")
        elif kind == b"IDAT":
            compressed.extend(body)
        elif kind == b"IEND":
            break
    if width is None or height is None:
        raise ValueError("PNG has no IHDR chunk")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    stride = width * channels
    decoded = zlib.decompress(bytes(compressed))
    rows = np.empty((height, stride), dtype=np.uint8)
    previous = np.zeros(stride, dtype=np.uint8)
    cursor = 0
    for y in range(height):
        filter_type = decoded[cursor]
        cursor += 1
        current = np.frombuffer(decoded[cursor : cursor + stride], dtype=np.uint8).copy()
        cursor += stride
        if filter_type == 0:
            pass
        elif filter_type == 1:
            for x in range(channels, stride):
                current[x] = (int(current[x]) + int(current[x - channels])) & 0xFF
        elif filter_type == 2:
            current = (current.astype(np.int16) + previous).astype(np.uint8)
        elif filter_type == 3:
            for x in range(stride):
                left = int(current[x - channels]) if x >= channels else 0
                current[x] = (int(current[x]) + ((left + int(previous[x])) // 2)) & 0xFF
        elif filter_type == 4:
            for x in range(stride):
                left = int(current[x - channels]) if x >= channels else 0
                up = int(previous[x])
                upper_left = int(previous[x - channels]) if x >= channels else 0
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                predictor = left if pa <= pb and pa <= pc else (up if pb <= pc else upper_left)
                current[x] = (int(current[x]) + predictor) & 0xFF
        else:
            raise ValueError(f"unsupported PNG filter {filter_type}")
        rows[y] = current
        previous = current
    if channels == 1:
        return rows.reshape(height, width)
    return rows.reshape(height, width, channels)


def gray_float(image: np.ndarray) -> np.ndarray:
    array = np.asarray(image)
    if array.ndim == 3:
        array = 0.2126 * array[..., 0] + 0.7152 * array[..., 1] + 0.0722 * array[..., 2]
    if array.dtype == np.uint8:
        return array.astype(np.float64) / 255.0
    return array.astype(np.float64)


def bilinear_sample(
    image: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    fill: float = 0.0,
) -> np.ndarray:
    """Bilinearly sample an image at floating-point coordinates."""

    image = np.asarray(image, dtype=np.float64)
    height, width = image.shape[:2]
    xs = np.asarray(xs, dtype=np.float64)
    ys = np.asarray(ys, dtype=np.float64)
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    fx = xs - x0
    fy = ys - y0
    out = np.full(xs.shape, fill, dtype=np.float64)
    for dy in (0, 1):
        for dx in (0, 1):
            xi = x0 + dx
            yi = y0 + dy
            valid = (xi >= 0) & (xi < width) & (yi >= 0) & (yi < height)
            weight = (fx if dx else 1.0 - fx) * (fy if dy else 1.0 - fy)
            out[valid] += image[yi[valid], xi[valid]] * weight[valid]
    return out


def sample_translation(
    image: np.ndarray,
    offset_x: float,
    offset_y: float,
    fill: float = 0.0,
) -> np.ndarray:
    height, width = image.shape[:2]
    yy, xx = np.indices((height, width), dtype=np.float64)
    return bilinear_sample(image, xx + offset_x, yy + offset_y, fill=fill)


def resize_bilinear(image: np.ndarray, width: int, height: int) -> np.ndarray:
    src_h, src_w = image.shape[:2]
    if src_h == height and src_w == width:
        return np.asarray(image).copy()
    x_scale = src_w / width
    y_scale = src_h / height
    ys, xs = np.indices((height, width), dtype=np.float64)
    source_x = (xs + 0.5) * x_scale - 0.5
    source_y = (ys + 0.5) * y_scale - 0.5
    source_x = np.clip(source_x, 0, src_w - 1)
    source_y = np.clip(source_y, 0, src_h - 1)
    result = bilinear_sample(image, source_x, source_y)
    if image.dtype == np.uint8:
        return np.clip(np.rint(result), 0, 255).astype(np.uint8)
    return result


def crop_array(image: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    height, width = image.shape[:2]
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(width, int(x1)), min(height, int(y1))
    if x1 <= x0 or y1 <= y0:
        raise ValueError("crop rectangle is empty")
    return image[y0:y1, x0:x1].copy()


def soft_blur(image: np.ndarray, passes: int = 1) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    for _ in range(max(0, passes)):
        padded = np.pad(array, 1, mode="edge")
        array = (
            padded[:-2, 1:-1] * 0.25
            + padded[2:, 1:-1] * 0.25
            + padded[1:-1, :-2] * 0.25
            + padded[1:-1, 2:] * 0.25
            + padded[1:-1, 1:-1] * 0.5
            + padded[:-2, :-2] * 0.125
            + padded[:-2, 2:] * 0.125
            + padded[2:, :-2] * 0.125
            + padded[2:, 2:] * 0.125
        ) / 2.0
    return array


def unsharp_mask(image: np.ndarray, amount: float = 0.4) -> np.ndarray:
    """Restore edge contrast lost to bilinear motion resampling."""

    array = np.asarray(image, dtype=np.float64)
    padded = np.pad(array, 1, mode="edge")
    blurred = (
        padded[:-2, :-2]
        + 2.0 * padded[:-2, 1:-1]
        + padded[:-2, 2:]
        + 2.0 * padded[1:-1, :-2]
        + 4.0 * padded[1:-1, 1:-1]
        + 2.0 * padded[1:-1, 2:]
        + padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
    ) / 16.0
    restored = array + float(amount) * (array - blurred)
    return np.clip(restored, 0.0, 1.0)
