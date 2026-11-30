"""Deterministic image/array/JSON I/O plus atomic output publication."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import numpy as np
from PIL import Image

from .errors import RoadTexError, fail


def resolve_path(base: Path, value: str | os.PathLike[str]) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        fail("E_IMAGE_MISSING", "JSON file is missing", files=[str(path)])
    except (OSError, json.JSONDecodeError) as exc:
        fail("E_SCHEMA", f"Cannot read JSON: {exc}", files=[str(path)])
    if not isinstance(data, dict):
        fail("E_SCHEMA", "Top-level JSON value must be an object", files=[str(path)])
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")


def load_rgb(path: Path) -> np.ndarray:
    try:
        with Image.open(path) as image:
            array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    except FileNotFoundError:
        fail("E_IMAGE_MISSING", "Image file is missing", files=[str(path)])
    except OSError as exc:
        fail("E_IMAGE_SIZE", f"Cannot decode image: {exc}", files=[str(path)])
    if array.ndim != 3 or array.shape[2] != 3 or min(array.shape[:2]) <= 0:
        fail("E_IMAGE_SIZE", "Image must be non-empty RGB", files=[str(path)])
    return array


def load_gray(path: Path) -> np.ndarray:
    try:
        with Image.open(path) as image:
            array = np.asarray(image.convert("L"), dtype=np.uint8)
    except FileNotFoundError:
        fail("E_IMAGE_MISSING", "Mask file is missing", files=[str(path)])
    except OSError as exc:
        fail("E_MASK_VALUE", f"Cannot decode mask: {exc}", files=[str(path)])
    if array.ndim != 2:
        fail("E_MASK_SIZE", "Mask must be two-dimensional", files=[str(path)])
    return array


def save_png(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if array.ndim == 2:
        data = np.clip(array, 0, 255).astype(np.uint8)
        image = Image.fromarray(data, mode="L")
    elif array.ndim == 3 and array.shape[2] == 3:
        data = np.clip(array, 0, 255).astype(np.uint8)
        image = Image.fromarray(data, mode="RGB")
    else:
        raise ValueError(f"Unsupported PNG array shape: {array.shape}")
    image.save(path, format="PNG", compress_level=3, optimize=False)


def save_npy(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        np.save(handle, np.asarray(array), allow_pickle=False)


def load_npy(path: Path) -> np.ndarray:
    try:
        return np.load(path, allow_pickle=False)
    except FileNotFoundError:
        fail("E_IMAGE_MISSING", "Array file is missing", files=[str(path)])
    except (OSError, ValueError) as exc:
        fail("E_SCHEMA", f"Cannot decode array: {exc}", files=[str(path)])


@contextmanager
def atomic_output(output_dir: Path) -> Iterator[Path]:
    """Compute in a sibling staging directory, then publish as one unit."""

    output_dir = output_dir.resolve()
    parent = output_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.tmp-", dir=parent))
    backup: Path | None = None
    try:
        yield staging
        if output_dir.exists():
            backup = Path(
                tempfile.mkdtemp(prefix=f".{output_dir.name}.old-", dir=parent)
            )
            backup.rmdir()
            output_dir.replace(backup)
        staging.replace(output_dir)
        if backup is not None and backup.exists():
            shutil.rmtree(backup)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if backup is not None and backup.exists() and not output_dir.exists():
            backup.replace(output_dir)
        raise


def ensure_finite(name: str, array: np.ndarray, files: list[str]) -> None:
    if not np.all(np.isfinite(array)):
        fail(
            "E_NUMERIC",
            f"Non-finite numeric value encountered in {name}",
            files=files,
            details={"array": name},
        )


def json_safe(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, float):
        if not np.isfinite(value):
            raise RoadTexError("E_NUMERIC", "Cannot serialize non-finite float")
    return value
