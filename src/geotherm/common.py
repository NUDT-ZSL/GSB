"""配置、路径与确定性 IO 工具（仅依赖 NumPy + 标准库）。"""
from __future__ import annotations

import csv
import json
import struct
import zlib
from pathlib import Path
from typing import Any, Iterable

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


def load_config(root: Path | str | None = None) -> dict[str, Any]:
    root = Path(root) if root is not None else ROOT
    with (root / "config" / "field_config.json").open("r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve(root: Path, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else root / p


def load_json(path: Path | str) -> Any:
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def dump_json(obj: Any, path: Path | str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")


def write_csv(path: Path | str, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        if fieldnames is None:
            fieldnames = []
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
        return
    if fieldnames is None:
        fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def read_csv(path: Path | str) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def save_npy(path: Path | str, arr: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, arr)


def load_npy(path: Path | str) -> np.ndarray:
    return np.load(Path(path), allow_pickle=False)


def sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def frame_hash(frame: np.ndarray) -> str:
    return sha256_bytes(np.ascontiguousarray(frame).tobytes())


# ---------------------------------------------------------------------------
# 纯 NumPy + zlib 的 PNG 写出（灰度 HxW 或 RGB HxWx3，uint8）
# ---------------------------------------------------------------------------

def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def write_png(path: Path | str, image: np.ndarray) -> None:
    """把 uint8 灰度 (H,W) 或 RGB (H,W,3) 数组写成 PNG。"""
    image = np.asarray(image)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if image.dtype != np.uint8:
        image = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    if image.ndim == 2:
        height, width = image.shape
        color_type = 0
        channels = 1
        raw = image
    elif image.ndim == 3 and image.shape[2] == 3:
        height, width, _ = image.shape
        color_type = 2
        channels = 3
        raw = image
    else:
        raise ValueError(f"不支持的 PNG 图像形状: {image.shape}")

    scanlines = b"".join(b"\x00" + np.ascontiguousarray(raw[y]).tobytes() for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", ihdr)
    png += _png_chunk(b"IDAT", zlib.compress(scanlines, level=6))
    png += _png_chunk(b"IEND", b"")
    path.write_bytes(png)


def draw_rectangle(img: np.ndarray, y0: int, y1: int, x0: int, x1: int,
                   color: tuple[int, int, int], thickness: int = 1) -> np.ndarray:
    """在 RGB 图像上画矩形框（坐标为重建帧 0-based 像素坐标，区间半开）。"""
    out = np.ascontiguousarray(img).copy()
    h, w = out.shape[:2]
    y0c = max(0, min(int(y0), h - 1))
    y1c = max(0, min(int(y1) - 1, h - 1))
    x0c = max(0, min(int(x0), w - 1))
    x1c = max(0, min(int(x1) - 1, w - 1))
    t = max(1, int(thickness))
    for d in range(t):
        yy0, yy1 = y0c + d, y1c - d
        xx0, xx1 = x0c + d, x1c - d
        if 0 <= yy0 <= h - 1:
            out[yy0, xx0:xx1 + 1] = color
        if 0 <= yy1 <= h - 1:
            out[yy1, xx0:xx1 + 1] = color
        if 0 <= xx0 <= w - 1:
            out[yy0:yy1 + 1, xx0] = color
        if 0 <= xx1 <= w - 1:
            out[yy0:yy1 + 1, xx1] = color
    return out


def gray_to_rgb(img: np.ndarray) -> np.ndarray:
    img = np.clip(np.rint(img), 0, 255).astype(np.uint8)
    if img.ndim == 2:
        return np.repeat(img[:, :, None], 3, axis=2)
    return img.astype(np.uint8)


def contact_sheet(frames: Iterable[np.ndarray], cols: int = 4, gap: int = 2,
                  background: int = 20) -> np.ndarray:
    """把若干同尺寸灰度/RGB 帧拼成接触图，帧间留固定间隙。"""
    frames = [gray_to_rgb(f) for f in frames]
    if not frames:
        raise ValueError("contact_sheet 需要至少一帧")
    h, w = frames[0].shape[:2]
    rows = (len(frames) + cols - 1) // cols
    sheet = np.full((rows * h + (rows + 1) * gap, cols * w + (cols + 1) * gap, 3),
                    background, dtype=np.uint8)
    for idx, frame in enumerate(frames):
        r, c = divmod(idx, cols)
        y = gap + r * (h + gap)
        x = gap + c * (w + gap)
        sheet[y:y + h, x:x + w] = frame
    return sheet
