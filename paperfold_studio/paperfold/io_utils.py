"""Deterministic JSON output and tiny stdlib image writers.

JSON is serialized with sorted keys and a fixed indent so that identical
parameters produce byte-for-byte identical files on reruns.  PNG encoding
uses only ``zlib``/``struct``; PGM (P5) masks are written for exact pixel
cross-checks.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def dump_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    text = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    target.write_text(text + "\n", encoding="utf-8", newline="\n")
    return target


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_pgm_mask(path: str | Path, mask: np.ndarray) -> Path:
    """Write a boolean/HxW mask as an 8-bit PGM (P5), foreground=255."""
    target = Path(path)
    ensure_dir(target.parent)
    arr = np.asarray(mask, dtype=bool)
    if arr.ndim != 2:
        raise ValueError("PGM mask must be 2D")
    height, width = arr.shape
    pixels = np.where(arr, np.uint8(255), np.uint8(0))
    header = f"P5\n{width} {height}\n255\n".encode("ascii")
    target.write_bytes(header + pixels.tobytes())
    return target


def read_pgm_mask(path: str | Path) -> np.ndarray:
    data = Path(path).read_bytes()
    if not data.startswith(b"P5"):
        raise ValueError(f"not a P5 PGM file: {path}")
    index = 2
    tokens: list[bytes] = []
    while len(tokens) < 3:
        while data[index] in b" \t\r\n":
            index += 1
        if data[index] == ord("#"):
            while data[index] not in b"\r\n":
                index += 1
            continue
        start = index
        while data[index] not in b" \t\r\n":
            index += 1
        tokens.append(data[start:index])
    index += 1  # single whitespace after maxval
    width = int(tokens[0])
    height = int(tokens[1])
    maxval = int(tokens[2])
    if maxval != 255:
        raise ValueError(f"unsupported PGM maxval {maxval}")
    pixels = np.frombuffer(data[index : index + width * height], dtype=np.uint8)
    return (pixels.reshape(height, width) > 127)


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    chunk = chunk_type + payload
    return (
        struct.pack(">I", len(payload))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)
    )


def write_png_gray(path: str | Path, gray: np.ndarray) -> Path:
    """Write an HxW uint8 grayscale PNG."""
    target = Path(path)
    ensure_dir(target.parent)
    arr = np.asarray(gray, dtype=np.uint8)
    if arr.ndim != 2:
        raise ValueError("gray PNG must be HxW")
    height, width = arr.shape
    raw = b"".join(b"\x00" + arr[row].tobytes() for row in range(height))
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(
        b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    )
    png += _png_chunk(b"IDAT", zlib.compress(raw, level=9))
    png += _png_chunk(b"IEND", b"")
    target.write_bytes(png)
    return target


def write_png_rgb(path: str | Path, rgb: np.ndarray) -> Path:
    """Write an HxWx3 uint8 RGB PNG."""
    target = Path(path)
    ensure_dir(target.parent)
    arr = np.asarray(rgb, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("RGB PNG must be HxWx3")
    height, width, _ = arr.shape
    raw = b"".join(b"\x00" + arr[row].tobytes() for row in range(height))
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(
        b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    )
    png += _png_chunk(b"IDAT", zlib.compress(raw, level=9))
    png += _png_chunk(b"IEND", b"")
    target.write_bytes(png)
    return target


def rounded(value: float, digits: int = 6) -> float:
    """Round a float for stable, compact JSON output."""
    if value is None:
        return None
    return float(f"{float(value):.{digits}f}")
