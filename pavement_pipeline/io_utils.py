from __future__ import annotations

import csv
import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np


def ensure_dir(path: str | Path) -> Path:
    resolved = Path(path)
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, image: np.ndarray) -> None:
    array = np.asarray(image)
    if array.dtype != np.uint8:
        if array.dtype == np.bool_:
            array = array.astype(np.uint8) * 255
        else:
            array = np.clip(array, 0, 255).astype(np.uint8)

    if array.ndim == 2:
        color_type = 0
    elif array.ndim == 3 and array.shape[2] == 3:
        color_type = 2
    elif array.ndim == 3 and array.shape[2] == 4:
        color_type = 6
    else:
        raise ValueError("PNG image must be HxW, HxWx3, or HxWx4")

    height, width = array.shape[:2]
    rows = []
    for row in array:
        rows.append(b"\x00" + np.ascontiguousarray(row).tobytes())
    raw = b"".join(rows)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=9))
        + _png_chunk(b"IEND", b"")
    )
    target = Path(path)
    ensure_dir(target.parent)
    target.write_bytes(data)


def save_json(path: str | Path, value: Mapping[str, Any] | list[Any]) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    target.write_text(text + "\n", encoding="utf-8")


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _format_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if number == 0.0:
            number = 0.0
        return f"{number:.6f}"
    if isinstance(value, (int, np.integer)):
        return int(value)
    return value


def write_csv(
    path: str | Path,
    rows: Iterable[Mapping[str, Any]],
    fieldnames: list[str] | None = None,
) -> None:
    materialized = list(rows)
    if fieldnames is None:
        fieldnames = list(materialized[0].keys()) if materialized else []
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in materialized:
            writer.writerow({key: _format_cell(row.get(key)) for key in fieldnames})


def sha256_array(array: np.ndarray) -> str:
    value = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(str(value.dtype).encode("ascii"))
    digest.update(str(value.shape).encode("ascii"))
    digest.update(value.tobytes())
    return digest.hexdigest()


def sha256_json(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_rows(rows: Iterable[Mapping[str, Any]], keys: Iterable[str]) -> list[dict[str, Any]]:
    selected = list(keys)
    normalized: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = {}
        for key in selected:
            value = row.get(key)
            if isinstance(value, (float, np.floating)):
                value = round(float(value), 6)
            elif isinstance(value, (int, np.integer)):
                value = int(value)
            item[key] = value
        normalized.append(item)
    return normalized
