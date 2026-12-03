"""Small, dependency-free deterministic image and JSON utilities."""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ConfigError, RunError


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(
        ">I", zlib.crc32(kind + payload) & 0xFFFFFFFF
    )


def write_png(path: str | Path, image: np.ndarray) -> None:
    """Write a deterministic 8-bit grayscale or RGB PNG without Pillow."""

    path = Path(path)
    image = np.asarray(image)
    if image.ndim == 2:
        color_type = 0
        payload = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    elif image.ndim == 3 and image.shape[2] == 3:
        color_type = 2
        payload = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    else:
        raise ValueError("PNG image must be HxW gray or HxWx3 RGB")
    height, width = payload.shape[:2]
    rows = payload.reshape(height, -1)
    filtered = np.concatenate(
        (np.zeros((height, 1), dtype=np.uint8), rows), axis=1
    )
    idat = zlib.compress(filtered.tobytes(order="C"), level=9)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    data = (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def read_npy_image(path: str | Path) -> np.ndarray:
    path = Path(path)
    try:
        arr = np.load(path, allow_pickle=False)
    except FileNotFoundError as exc:
        raise RunError("image", f"图像文件不存在: {path}") from exc
    except Exception as exc:
        raise RunError("image", f"无法读取图像 {path}: {exc}") from exc
    if arr.ndim != 2:
        raise RunError("image", f"图像必须是二维灰度数组，实际维度为 {arr.ndim}")
    if not np.issubdtype(arr.dtype, np.number):
        raise RunError("image", "图像数组必须为数值类型")
    return np.asarray(arr)


def save_npy(path: str | Path, array: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, np.asarray(array), allow_pickle=False)


def write_json(path: str | Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8")


def read_json(path: str | Path, field: str = "config") -> Any:
    path = Path(path)
    if not path.exists():
        raise ConfigError(field, f"文件不存在: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(field, f"JSON 格式错误: 第 {exc.lineno} 行第 {exc.colno} 列") from exc
    except OSError as exc:
        raise ConfigError(field, f"无法读取文件: {path}: {exc}") from exc


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def heatmap_rgb(values: np.ndarray) -> np.ndarray:
    """Map a 0..1 scalar field to a deterministic blue-to-red heat map."""

    x = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    red = np.clip(1.5 - np.abs(3.0 * x - 2.0), 0.0, 1.0)
    green = np.clip(1.5 - np.abs(3.0 * x - 1.0), 0.0, 1.0)
    blue = np.clip(1.5 - np.abs(3.0 * x), 0.0, 1.0)
    return np.stack((red, green, blue), axis=-1) * 255.0


def json_hash(obj: Any) -> str:
    raw = json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
