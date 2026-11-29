"""Small, dependency-free file helpers.

Images are stored both as ``.npy`` arrays (lossless verification) and PNG
files (human inspection).  The PNG encoder is intentionally minimal so the
only third-party runtime dependency is NumPy.
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import tempfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from .errors import E_OUTPUT_IO, E_SCENE_IO, E_SCENE_JSON, ArchvizError, fail


def read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        raise ArchvizError(E_SCENE_IO, "$.path", f"File does not exist: {path}")
    except json.JSONDecodeError as exc:
        raise ArchvizError(
            E_SCENE_JSON,
            "$",
            f"Invalid JSON in {path}: line {exc.lineno}, column {exc.colno}",
        )
    except OSError as exc:
        raise ArchvizError(E_SCENE_IO, "$.path", f"Cannot read {path}: {exc}")


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    os.replace(tmp, path)


def load_array(spec: Any, base_dir: Path, field: str) -> np.ndarray:
    """Load a NumPy/raw binary array from a JSON array descriptor.

    Accepted forms:

    * ``"mesh.vertices.npy"``
    * ``{"path": "mesh.vertices.f32", "shape": [12, 3], "dtype": "float32"}``
    * ``{"path": "mesh.vertices.npy"}``
    """

    if isinstance(spec, str):
        path = (base_dir / spec).resolve()
        shape = None
        dtype = None
    elif isinstance(spec, dict):
        rel = spec.get("path")
        if not isinstance(rel, str):
            fail(E_SCENE_IO, f"{field}.path", "Binary array descriptor requires a path")
        path = (base_dir / rel).resolve()
        shape = spec.get("shape")
        dtype = spec.get("dtype")
    else:
        fail(E_SCENE_IO, field, "Expected an array path or array descriptor")

    try:
        if path.suffix.lower() == ".npy":
            array = np.load(path, allow_pickle=False)
        else:
            if shape is None:
                fail(
                    E_SCENE_IO,
                    f"{field}.shape",
                    "Raw binary arrays require an explicit shape",
                )
            if dtype is None:
                dtype = "float32"
            array = np.fromfile(path, dtype=np.dtype(dtype)).reshape(tuple(shape))
    except FileNotFoundError:
        fail(E_SCENE_IO, f"{field}.path", f"Binary array does not exist: {path}")
    except (OSError, ValueError) as exc:
        fail(E_SCENE_IO, f"{field}.path", f"Cannot load binary array {path}: {exc}")
    return np.asarray(array)


def write_npy(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as handle:
        np.save(handle, np.asarray(array), allow_pickle=False)
    os.replace(tmp, path)


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png(path: Path, rgb: np.ndarray) -> None:
    """Write an ``H x W x 3`` uint8 image without Pillow."""

    image = np.asarray(rgb)
    if image.dtype != np.uint8:
        image = np.clip(image, 0.0, 1.0)
        image = np.rint(image * 255.0).astype(np.uint8)
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("write_png expects an H x W x 3 array")

    height, width, _ = image.shape
    scanlines = b"".join(b"\x00" + image[row].tobytes() for row in range(height))
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(
            b"IHDR",
            struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
        )
        + _png_chunk(b"IDAT", zlib.compress(scanlines, level=9))
        + _png_chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("wb") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except OSError as exc:
        raise ArchvizError(E_OUTPUT_IO, f"$.outputs.{path.name}", str(exc))


def to_uint8(image: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(image, 0.0, 1.0) * 255.0).astype(np.uint8)


@contextmanager
def atomic_output_dir(final: Path) -> Iterator[Path]:
    """Stage a complete result tree and publish it only on success."""

    final = final.resolve()
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{final.name}.tmp-", dir=final.parent))
    try:
        yield tmp
        if final.exists():
            if final.is_dir():
                shutil.rmtree(final)
            else:
                final.unlink()
        os.replace(tmp, final)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def copy_json_safe(source: Path, destination: Path) -> None:
    payload = read_json(source)
    write_json(destination, payload)
