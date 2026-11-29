"""Deterministic image, mask and JSON helpers."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def ensure_dir(path: str | Path) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def read_rgb(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)


def read_rgba(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGBA"), dtype=np.uint8)


def read_mask(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.uint8) > 127


def read_alpha(path: str | Path) -> np.ndarray:
    image = Image.open(path)
    if image.mode in ("I;16", "I;16B", "I;16L", "I"):
        return np.asarray(image, dtype=np.uint16).astype(np.float32) / 65535.0
    return np.asarray(image.convert("L"), dtype=np.float32) / 255.0


def _png_save(array: np.ndarray, path: str | Path) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    image = Image.fromarray(array)
    image.save(target, format="PNG", compress_level=6, optimize=False)


def write_rgb(array: np.ndarray, path: str | Path) -> None:
    array = np.clip(np.asarray(array), 0, 255).astype(np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError(f"expected HxWx3 RGB image, got {array.shape}")
    _png_save(array, path)


def write_rgba(array: np.ndarray, path: str | Path) -> None:
    array = np.clip(np.asarray(array), 0, 255).astype(np.uint8)
    if array.ndim != 3 or array.shape[2] != 4:
        raise ValueError(f"expected HxWx4 RGBA image, got {array.shape}")
    _png_save(array, path)


def write_mask(mask: np.ndarray, path: str | Path) -> None:
    array = (np.asarray(mask, dtype=bool).astype(np.uint8) * 255)
    _png_save(array, path)


def write_alpha(alpha: np.ndarray, path: str | Path) -> None:
    array = np.rint(np.clip(alpha, 0.0, 1.0) * 65535.0).astype(np.uint16)
    _png_save(array, path)


def write_npy(array: np.ndarray, path: str | Path) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    with open(target, "wb") as handle:
        np.save(handle, np.asarray(array), allow_pickle=False)


def write_json(data: Any, path: str | Path) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    encoded = json.dumps(
        data,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ": "),
    )
    target.write_text(encoded + "\n", encoding="utf-8")


def read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_array(array: np.ndarray) -> str:
    array = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(str(array.shape).encode("ascii"))
    digest.update(array.dtype.str.encode("ascii"))
    digest.update(array.tobytes())
    return digest.hexdigest()


def stable_json_hash(data: Any) -> str:
    payload = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def truth_fingerprint(dataset_dir: str | Path) -> str:
    root = Path(dataset_dir)
    entries = []
    truth_root = root / "truth"
    if truth_root.exists():
        for path in sorted(truth_root.rglob("*")):
            if path.is_file():
                entries.append(
                    {
                        "path": path.relative_to(root).as_posix(),
                        "sha256": sha256_file(path),
                    }
                )
    return stable_json_hash(entries)


def copy_file(source: str | Path, target: str | Path) -> None:
    source = Path(source)
    target = Path(target)
    ensure_dir(target.parent)
    with open(source, "rb") as src, open(target, "wb") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            dst.write(chunk)


def atomic_replace(source: str | Path, target: str | Path) -> None:
    os.replace(source, target)
