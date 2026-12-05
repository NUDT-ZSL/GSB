from __future__ import annotations

import csv
import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


def ensure_dir(path: str | Path) -> Path:
    result = Path(path)
    result.mkdir(parents=True, exist_ok=True)
    return result


def write_json(path: str | Path, payload: Any, *, pretty: bool = True) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if pretty:
        text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    else:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    target.write_text(text + "\n", encoding="utf-8")
    return target


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def array_fingerprint(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def write_csv(path: str | Path, rows: Sequence[dict[str, Any]], fields: Sequence[str] | None = None) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        fields = list(rows[0].keys()) if rows else []
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return target


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    chunk = chunk_type + data
    return struct.pack(">I", len(data)) + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)


def write_png(path: str | Path, image: np.ndarray) -> Path:
    """Write an 8-bit grayscale or RGB PNG using only the standard library."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(image)
    if not np.issubdtype(arr.dtype, np.integer):
        arr = np.clip(np.round(arr), 0, 255).astype(np.uint8)
    elif arr.dtype != np.uint8:
        arr = np.clip(arr.astype(np.float64), 0, 255).astype(np.uint8)

    if arr.ndim == 2:
        height, width = arr.shape
        color_type = 0
        channels = 1
    elif arr.ndim == 3 and arr.shape[2] in (3, 4):
        height, width, channels = arr.shape
        color_type = 2 if channels == 3 else 6
    else:
        raise ValueError(f"unsupported PNG array shape: {arr.shape}")

    scanlines = [b"\x00" + np.ascontiguousarray(row).tobytes() for row in arr]
    raw = b"".join(scanlines)
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(raw, level=6))
    png += _png_chunk(b"IEND", b"")
    target.write_bytes(png)
    return target


def write_gray_png(path: str | Path, image: np.ndarray) -> Path:
    return write_png(path, image)


def clip_uint8(image: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(image), 0, 255).astype(np.uint8)


def flatten_coordinates(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    coords = np.argwhere(np.asarray(mask, dtype=bool))
    if coords.size == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    return coords[:, 0].astype(np.int64), coords[:, 1].astype(np.int64)
