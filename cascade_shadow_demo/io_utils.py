"""Small filesystem, JSON/CSV and PNG helpers using only the standard library."""

from __future__ import annotations

import csv
import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def ensure_dir(path: str | Path) -> Path:
    result = Path(path)
    result.mkdir(parents=True, exist_ok=True)
    return result


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    ensure_dir(target.parent)

    def default(obj: Any) -> Any:
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            return float(obj)
        if isinstance(obj, (np.bool_,)):
            return bool(obj)
        if isinstance(obj, Path):
            return str(obj)
        raise TypeError(f"JSON cannot serialize {type(obj).__name__}")

    with target.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, default=default)
        handle.write("\n")
    return target


def write_text(path: str | Path, text: str) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    target.write_text(text, encoding="utf-8")
    return target


def write_csv(path: str | Path, rows: list[dict[str, Any]], fields: list[str] | None = None) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    if not rows:
        fields = fields or []
    else:
        fields = fields or list(rows[0].keys())
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return target


def read_csv(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    chunk = chunk_type + data
    crc = zlib.crc32(chunk) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk + struct.pack(">I", crc)


def write_png(path: str | Path, image: np.ndarray) -> Path:
    """Write an 8-bit grayscale, RGB or RGBA PNG without Pillow."""
    target = Path(path)
    ensure_dir(target.parent)
    array = np.asarray(image)
    if array.dtype != np.uint8:
        raise ValueError("write_png requires uint8 image data")
    if array.ndim == 2:
        height, width = array.shape
        color_type = 0
        channels = 1
    elif array.ndim == 3 and array.shape[2] in (3, 4):
        height, width, channels = array.shape
        color_type = 2 if channels == 3 else 6
    else:
        raise ValueError(f"Unsupported PNG shape: {array.shape}")

    scanlines = []
    for row in array:
        scanlines.append(b"\x00" + np.ascontiguousarray(row).tobytes())
    raw = b"".join(scanlines)
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(raw, level=6))
    png += _png_chunk(b"IEND", b"")
    target.write_bytes(png)
    return target


def normalize_image(values: np.ndarray, low: float | None = None, high: float | None = None) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(array)
    if not np.any(finite):
        return np.zeros(array.shape, dtype=np.uint8)
    if low is None:
        low = float(np.min(array[finite]))
    if high is None:
        high = float(np.max(array[finite]))
    if high - low < 1e-12:
        return np.zeros(array.shape, dtype=np.uint8)
    scaled = (array - low) / (high - low)
    return np.clip(np.round(scaled * 255.0), 0, 255).astype(np.uint8)


def save_npz(path: str | Path, **arrays: np.ndarray) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    np.savez_compressed(target, **arrays)
    return target


def load_npz(path: str | Path) -> dict[str, np.ndarray]:
    with np.load(Path(path), allow_pickle=False) as archive:
        return {name: archive[name] for name in archive.files}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def array_fingerprint(array: np.ndarray) -> str:
    return sha256_bytes(np.ascontiguousarray(array).tobytes())[:16]


def copy_file(source: str | Path, target_dir: str | Path, name: str | None = None) -> Path:
    source_path = Path(source)
    target_directory = ensure_dir(target_dir)
    target = target_directory / (name or source_path.name)
    target.write_bytes(source_path.read_bytes())
    return target
