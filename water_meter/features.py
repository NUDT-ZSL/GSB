"""HOG feature extraction over annotated dial character regions."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .config import HOGConfig
from .dataset import Dataset


def resize_bilinear(image: np.ndarray, height: int, width: int) -> np.ndarray:
    """Resize a 2-D grayscale image with deterministic bilinear sampling."""

    image = np.asarray(image, dtype=np.float64)
    if image.ndim != 2:
        raise ValueError("grayscale image must be two-dimensional")
    src_h, src_w = image.shape
    if src_h == 0 or src_w == 0:
        raise ValueError("image must not be empty")
    if height <= 0 or width <= 0:
        raise ValueError("target size must be positive")
    if src_h == height and src_w == width:
        return image.copy()

    y = (np.arange(height, dtype=np.float64) + 0.5) * src_h / height - 0.5
    x = (np.arange(width, dtype=np.float64) + 0.5) * src_w / width - 0.5
    y = np.clip(y, 0.0, src_h - 1.0)
    x = np.clip(x, 0.0, src_w - 1.0)
    y0 = np.floor(y).astype(np.int64)
    x0 = np.floor(x).astype(np.int64)
    y1 = np.minimum(y0 + 1, src_h - 1)
    x1 = np.minimum(x0 + 1, src_w - 1)
    wy = (y - y0)[:, None]
    wx = (x - x0)[None, :]
    top = image[y0[:, None], x0[None, :]] * (1.0 - wx) + image[
        y0[:, None], x1[None, :]
    ] * wx
    bottom = image[y1[:, None], x0[None, :]] * (1.0 - wx) + image[
        y1[:, None], x1[None, :]
    ] * wx
    return top * (1.0 - wy) + bottom * wy


def _crop(image: np.ndarray, bbox: Iterable[int]) -> np.ndarray:
    x, y, width, height = [int(value) for value in bbox]
    if width <= 0 or height <= 0:
        raise ValueError("annotation bbox has non-positive size")
    if y < 0 or x < 0 or y + height > image.shape[0] or x + width > image.shape[1]:
        raise ValueError("annotation bbox lies outside the image")
    return image[y : y + height, x : x + width]


def hog_features(image: np.ndarray, config: HOGConfig | None = None) -> np.ndarray:
    """Extract a block-normalized HOG descriptor.

    Subtracting the crop mean before differentiating removes additive
    illumination offsets (dirt/reflection).  Block L2-Hys normalization then
    removes local multiplicative contrast changes and clips saturated stains.
    """

    cfg = config or HOGConfig()
    crop = resize_bilinear(image, cfg.image_height, cfg.image_width)
    crop = crop - float(np.mean(crop))
    std = float(np.std(crop))
    if std > cfg.epsilon:
        crop = crop / std

    gy, gx = np.gradient(crop)
    magnitude = np.hypot(gx, gy)
    orientation = np.mod(np.arctan2(gy, gx), np.pi)

    cell_rows = cfg.image_height // cfg.cell_size
    cell_cols = cfg.image_width // cfg.cell_size
    if cell_rows < cfg.block_size or cell_cols < cfg.block_size:
        raise ValueError("image is too small for the requested HOG cells/blocks")

    cell_histograms = np.zeros(
        (cell_rows, cell_cols, cfg.orientation_bins), dtype=np.float64
    )
    bin_width = np.pi / cfg.orientation_bins
    for row in range(cfg.image_height):
        cell_y = row // cfg.cell_size
        for col in range(cfg.image_width):
            cell_x = col // cfg.cell_size
            position = orientation[row, col] / bin_width
            lower = int(np.floor(position)) % cfg.orientation_bins
            upper = (lower + 1) % cfg.orientation_bins
            weight = position - np.floor(position)
            value = magnitude[row, col]
            cell_histograms[cell_y, cell_x, lower] += value * (1.0 - weight)
            cell_histograms[cell_y, cell_x, upper] += value * weight

    blocks: list[np.ndarray] = []
    for block_row in range(0, cell_rows - cfg.block_size + 1, cfg.block_stride):
        for block_col in range(0, cell_cols - cfg.block_size + 1, cfg.block_stride):
            block = cell_histograms[
                block_row : block_row + cfg.block_size,
                block_col : block_col + cfg.block_size,
                :,
            ].reshape(-1)
            norm = float(np.sqrt(np.dot(block, block) + cfg.epsilon**2))
            block = block / norm
            block = np.minimum(block, cfg.l2_clip)
            norm = float(np.sqrt(np.dot(block, block) + cfg.epsilon**2))
            blocks.append(block / norm)
    return np.concatenate(blocks)


def extract_feature_records(
    dataset: Dataset, config: HOGConfig | None = None
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    cfg = config or HOGConfig()
    features: list[np.ndarray] = []
    rows: list[dict[str, Any]] = []
    for record in dataset.annotations:
        image = dataset.annotation_image(record)
        crop = _crop(image, record["bbox"])
        descriptor = hog_features(crop, cfg)
        features.append(descriptor)
        rows.append(
            {
                "sample_id": record["sample_id"],
                "split": record["split"],
                "meter_id": record.get("meter_id") or "",
                "position": (
                    int(record["position"])
                    if record.get("position") is not None
                    else -1
                ),
                "image_set": record["image_set"],
                "image_index": int(record["image_index"]),
                "bbox": list(record["bbox"]),
                "label": record.get("label"),
            }
        )
    if not features:
        raise ValueError("no character annotations were found")
    return np.vstack(features), rows


def save_feature_table(
    path: str | Path,
    features: np.ndarray,
    rows: list[dict[str, Any]],
) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as handle:
        fieldnames = [
            "sample_id",
            "split",
            "meter_id",
            "position",
            "image_set",
            "image_index",
            "bbox_x",
            "bbox_y",
            "bbox_w",
            "bbox_h",
            "label",
        ] + [f"hog_{index:03d}" for index in range(features.shape[1])]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row, feature in zip(rows, features):
            output_row = {
                "sample_id": row["sample_id"],
                "split": row["split"],
                "meter_id": row["meter_id"],
                "position": row["position"],
                "image_set": row["image_set"],
                "image_index": row["image_index"],
                "bbox_x": row["bbox"][0],
                "bbox_y": row["bbox"][1],
                "bbox_w": row["bbox"][2],
                "bbox_h": row["bbox"][3],
                "label": "" if row["label"] is None else row["label"],
            }
            output_row.update(
                {f"hog_{index:03d}": f"{value:.10g}" for index, value in enumerate(feature)}
            )
            writer.writerow(output_row)
    return output
