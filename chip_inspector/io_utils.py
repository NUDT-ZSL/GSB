"""Deterministic filesystem helpers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def stable_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def round_floats(value: Any, digits: int = 8) -> Any:
    if isinstance(value, float):
        if not np.isfinite(value):
            return None
        return round(value, digits)
    if isinstance(value, np.floating):
        if not np.isfinite(float(value)):
            return None
        return round(float(value), digits)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, dict):
        return {str(key): round_floats(item, digits) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [round_floats(item, digits) for item in value]
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        round_floats(value),
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    path.write_text(payload + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_png_u16(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(image)
    if array.dtype.kind == "f":
        array = np.clip(array, 0.0, 1.0) * 65535.0
    array = np.clip(np.rint(array), 0, 65535).astype(np.uint16)
    Image.fromarray(array).save(path, format="PNG", compress_level=6, optimize=False)


def write_png_rgb(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(image)
    if array.dtype.kind == "f":
        array = np.clip(array, 0.0, 1.0) * 255.0
    array = np.clip(np.rint(array), 0, 255).astype(np.uint8)
    if array.ndim == 2:
        array = np.repeat(array[..., None], 3, axis=2)
    Image.fromarray(array, mode="RGB").save(
        path, format="PNG", compress_level=6, optimize=False
    )


def write_png_rgba(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(image)
    if array.dtype.kind == "f":
        array = np.clip(array, 0.0, 1.0) * 255.0
    array = np.clip(np.rint(array), 0, 255).astype(np.uint8)
    Image.fromarray(array, mode="RGBA").save(
        path, format="PNG", compress_level=6, optimize=False
    )


def read_png_gray(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        if image.mode in {"I;16", "I;16B", "I;16L", "I"}:
            array = np.asarray(image, dtype=np.float64)
            return array / 65535.0
        if image.mode == "L":
            return np.asarray(image, dtype=np.float64) / 255.0
        return np.asarray(image.convert("L"), dtype=np.float64) / 255.0


def atomic_directory(output_dir: Path, build: callable) -> None:
    """Build a per-sample output directory and replace the old one atomically."""

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(
        tempfile.mkdtemp(prefix=f".{output_dir.name}.tmp-", dir=output_dir.parent)
    )
    try:
        build(temp_dir)
        if output_dir.exists():
            shutil.rmtree(output_dir)
        os.replace(temp_dir, output_dir)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def directory_hashes(paths: Iterable[Path], root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(paths):
        if path.is_file():
            hashes[str(path.relative_to(root))] = sha256_file(path)
    return hashes

