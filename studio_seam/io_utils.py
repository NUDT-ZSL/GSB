"""Small filesystem, image and tabular output helpers."""

from __future__ import annotations
import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from PIL import Image


def ensure_directory(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def json_default(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object is not JSON serializable: {type(value)!r}")


def write_json(path: str | Path, payload: Any, *, indent: int = 2) -> Path:
    path = Path(path)
    ensure_directory(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent,
                  default=json_default, sort_keys=False)
        handle.write("\n")
    return path


def write_csv(path: str | Path, rows: Iterable[dict[str, Any]],
              fieldnames: Sequence[str] | None = None) -> Path:
    path = Path(path)
    ensure_directory(path.parent)
    rows = list(rows)
    if fieldnames is None:
        fieldnames = []
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames),
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_scalar(row.get(key, "")) for key in fieldnames})
    return path


def _csv_scalar(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          default=json_default)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def load_rgb_image(path: str | Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def save_rgb_image(path: str | Path, rgb_float_or_uint8: np.ndarray) -> Path:
    array = np.asarray(rgb_float_or_uint8)
    if array.dtype != np.uint8:
        array = np.clip(np.rint(array.astype(np.float64) * 255.0), 0, 255).astype(np.uint8)
    ensure_directory(Path(path).parent)
    Image.fromarray(array, mode="RGB").save(path, format="PNG", optimize=True)
    return Path(path)


def save_gray_image(path: str | Path, luminance: np.ndarray) -> Path:
    array = np.clip(np.rint(np.asarray(luminance, dtype=np.float64) * 255.0),
                    0, 255).astype(np.uint8)
    ensure_directory(Path(path).parent)
    Image.fromarray(array, mode="L").save(path, format="PNG", optimize=True)
    return Path(path)


def save_npy(path: str | Path, array: np.ndarray, *, dtype: np.dtype | None = None) -> Path:
    path = Path(path)
    ensure_directory(path.parent)
    np.save(path, np.asarray(array, dtype=dtype) if dtype else np.asarray(array))
    return path


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=json_default).encode("utf-8")
