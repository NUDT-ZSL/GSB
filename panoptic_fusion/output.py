"""Deterministic output serialization."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from typing import Any, Iterable

import numpy as np
from PIL import Image

from .categories import CategorySpace
from .fusion import FusionResult
from .model import FrameInput


def prepare_output_directory(path: Path, overwrite: bool) -> None:
    if path.exists():
        if path.is_symlink() or not path.is_dir():
            raise ValueError("output path exists and is not a directory")
        non_empty = any(path.iterdir())
        if non_empty and not overwrite:
            raise FileExistsError(f"output directory is not empty: {path}")
        if overwrite:
            shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    for child in ("panoptic", "uncountable"):
        (path / child).mkdir(parents=True, exist_ok=True)


def _atomic_replace(tmp_path: Path, final_path: Path) -> None:
    os.replace(tmp_path, final_path)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    _atomic_replace(tmp, path)


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=False,
                )
            )
            handle.write("\n")
    _atomic_replace(tmp, path)


def write_npy(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as handle:
        np.save(handle, array, allow_pickle=False)
    _atomic_replace(tmp, path)


def write_npz(path: Path, arrays: dict[str, np.ndarray]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as handle:
        np.savez_compressed(handle, **arrays)
    _atomic_replace(tmp, path)


def write_png(path: Path, array: np.ndarray, mode: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    image = Image.fromarray(array, mode=mode)
    image.save(tmp, format="PNG")
    _atomic_replace(tmp, path)


def packed_label_rgba(labels: np.ndarray) -> np.ndarray:
    """Pack uint32 labels as big-endian RGBA bytes for lossless PNG storage."""

    big_endian = np.ascontiguousarray(labels, dtype=">u4")
    return big_endian.view(np.uint8).reshape(labels.shape[0], labels.shape[1], 4)


def unpack_label_rgba(image: np.ndarray) -> np.ndarray:
    rgba = np.ascontiguousarray(image, dtype=np.uint8)
    return np.frombuffer(rgba.tobytes(), dtype=">u4").reshape(
        rgba.shape[0], rgba.shape[1]
    ).astype(np.uint32)


def colorize_panoptic(
    labels: np.ndarray,
    space: CategorySpace,
) -> np.ndarray:
    from .fusion import decode_panoptic

    category_ids, instance_ids = decode_panoptic(labels)
    color_by_id = {
        category.category_id: np.asarray(category.color, dtype=np.float64)
        for category in space.categories
    }
    output = np.zeros((*labels.shape, 3), dtype=np.uint8)
    for category_id, base_color in color_by_id.items():
        mask = category_ids == category_id
        if not np.any(mask):
            continue
        factor = 0.72 + 0.28 * (
            (instance_ids.astype(np.uint32) * 37 + category_id * 11) % 29
        ) / 28.0
        shaded = np.clip(
            base_color[None, None, :] * factor[:, :, None], 0, 255
        ).astype(np.uint8)
        output[mask] = shaded[mask]
    return output


def save_frame_artifacts(
    output_dir: Path,
    frame: FrameInput,
    result: FusionResult,
    space: CategorySpace,
) -> dict[str, str]:
    frame_id = frame.spec.frame_id
    raw_path = output_dir / "panoptic" / f"{frame_id}.npy"
    packed_path = output_dir / "panoptic" / f"{frame_id}_label.png"
    color_path = output_dir / "panoptic" / f"{frame_id}_color.png"
    uncountable_npz_path = output_dir / "uncountable" / f"{frame_id}.npz"
    uncountable_png_path = output_dir / "uncountable" / f"{frame_id}_mask.png"
    uncountable_json_path = output_dir / "uncountable" / f"{frame_id}.json"

    write_npy(raw_path, result.labels)
    write_png(packed_path, packed_label_rgba(result.labels), mode="RGBA")
    write_png(color_path, colorize_panoptic(result.labels, space), mode="RGB")
    write_npz(
        uncountable_npz_path,
        {
            "mask": result.uncountable_mask.astype(np.uint8),
            "category_id": result.uncountable_category_ids.astype(np.uint16),
        },
    )
    write_png(
        uncountable_png_path,
        (result.uncountable_mask.astype(np.uint8) * 255),
        mode="L",
    )
    write_json(
        uncountable_json_path,
        {
            "frame_id": frame_id,
            "frame_index": frame.spec.index,
            "pixel_count": frame.pixel_count,
            "uncountable_pixels": result.stats["uncountable_pixels"],
            "uncountable_fraction": result.stats["uncountable_fraction"],
            "categories": result.uncountable_by_category,
        },
    )
    return {
        "panoptic_label_npy": str(raw_path.relative_to(output_dir)),
        "panoptic_label_png": str(packed_path.relative_to(output_dir)),
        "panoptic_color_png": str(color_path.relative_to(output_dir)),
        "uncountable_npz": str(uncountable_npz_path.relative_to(output_dir)),
        "uncountable_mask_png": str(
            uncountable_png_path.relative_to(output_dir)
        ),
        "uncountable_json": str(uncountable_json_path.relative_to(output_dir)),
    }
