"""Rasterized layer-mask outputs, area timelines, and jump events."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np

from .config import MASK_JUMP_MIN_PIXELS, MASK_JUMP_RELATIVE_THRESHOLD
from .generator import rasterize_layout
from .util import ensure_dir, read_json, write_json


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _mask_preview(masks: np.ndarray, labels: np.ndarray, frame_index: int) -> np.ndarray:
    colors = np.asarray(
        [
            [224, 106, 58],
            [52, 124, 186],
            [62, 170, 113],
        ],
        dtype=np.uint8,
    )
    height, width = masks.shape[2:]
    image = np.zeros((height, width, 3), dtype=np.uint8)
    for layer_index in range(masks.shape[1]):
        mask = masks[frame_index, layer_index]
        shade = 0.68 + 0.32 * (
            labels[frame_index, layer_index].astype(np.float64) / 255.0
        )
        image[mask] = np.clip(
            colors[layer_index][None, :] * shade[mask, None], 0, 255
        ).astype(np.uint8)
    return image


def build_mask_outputs(project_dir: str | Path, output_dir: str | Path) -> dict[str, Any]:
    project_path = Path(project_dir)
    out = ensure_dir(output_dir)
    layout = read_json(project_path / "layout.json")
    truth_masks = np.load(project_path / "ground_truth" / "masks.npy", allow_pickle=False)
    labels = np.load(project_path / "ground_truth" / "labels.npy", allow_pickle=False)
    masks, _ = rasterize_layout(layout)
    boundary_exact = bool(np.array_equal(masks, truth_masks))
    if not boundary_exact:
        mismatch = int(np.count_nonzero(masks != truth_masks))
        raise ValueError(f"rasterized masks differ from ground truth at {mismatch} pixels")

    n_frames, n_layers, height, width = masks.shape
    np.save(out / "masks.npy", masks, allow_pickle=False)
    mask_index = np.full((n_frames, height, width), -1, dtype=np.int8)
    for layer_index, layer in enumerate(layout["layers"]):
        mask_index[masks[:, layer_index]] = int(layer["layer_id"])
    np.save(out / "mask_index.npy", mask_index, allow_pickle=False)

    layer_names = {int(layer["layer_id"]): layer["name"] for layer in layout["layers"]}
    timestamps = {int(frame["frame_index"]): int(frame["timestamp_ms"]) for frame in layout["frames"]}
    area_rows: list[dict[str, Any]] = []
    jump_rows: list[dict[str, Any]] = []
    for frame_index in range(n_frames):
        for layer_index, layer in enumerate(layout["layers"]):
            layer_id = int(layer["layer_id"])
            area = int(np.count_nonzero(masks[frame_index, layer_index]))
            previous = (
                int(np.count_nonzero(masks[frame_index - 1, layer_index]))
                if frame_index > 0
                else area
            )
            delta = area - previous
            relative = abs(delta) / max(1, previous)
            threshold = max(
                MASK_JUMP_MIN_PIXELS,
                MASK_JUMP_RELATIVE_THRESHOLD * max(1, previous),
            )
            is_jump = frame_index > 0 and abs(delta) >= threshold
            area_rows.append(
                {
                    "frame_index": frame_index,
                    "timestamp_ms": timestamps[frame_index],
                    "layer_id": layer_id,
                    "layer_name": layer_names[layer_id],
                    "area_px": area,
                    "area_fraction": f"{area / (height * width):.9f}",
                    "delta_px": delta,
                    "delta_fraction": f"{delta / (height * width):.9f}",
                    "relative_delta": f"{relative:.9f}",
                    "jump": int(is_jump),
                }
            )
            if is_jump:
                jump_rows.append(
                    {
                        "frame_index": frame_index,
                        "timestamp_ms": timestamps[frame_index],
                        "layer_id": layer_id,
                        "layer_name": layer_names[layer_id],
                        "previous_area_px": previous,
                        "area_px": area,
                        "delta_px": delta,
                        "relative_delta": f"{relative:.9f}",
                    }
                )
    _write_csv(
        out / "mask_area_sequence.csv",
        [
            "frame_index",
            "timestamp_ms",
            "layer_id",
            "layer_name",
            "area_px",
            "area_fraction",
            "delta_px",
            "delta_fraction",
            "relative_delta",
            "jump",
        ],
        area_rows,
    )
    _write_csv(
        out / "mask_jumps.csv",
        [
            "frame_index",
            "timestamp_ms",
            "layer_id",
            "layer_name",
            "previous_area_px",
            "area_px",
            "delta_px",
            "relative_delta",
        ],
        jump_rows,
    )

    index_rows: list[dict[str, Any]] = []
    for frame_index in range(n_frames):
        row: dict[str, Any] = {
            "frame_index": frame_index,
            "timestamp_ms": timestamps[frame_index],
            "uncovered_pixels": int(np.count_nonzero(mask_index[frame_index] < 0)),
        }
        for layer_index, layer in enumerate(layout["layers"]):
            layer_id = int(layer["layer_id"])
            row[f"layer_{int(layer['layer_id'])}_pixels"] = int(
                np.count_nonzero(mask_index[frame_index] == layer_id)
            )
        index_rows.append(row)
    _write_csv(
        out / "mask_index_sequence.csv",
        [
            "frame_index",
            "timestamp_ms",
            "uncovered_pixels",
            "layer_0_pixels",
            "layer_1_pixels",
            "layer_2_pixels",
        ],
        index_rows,
    )

    preview = _mask_preview(masks, labels, 0)
    (out / "mask_preview_frame_000.ppm").write_bytes(
        f"P6\n{width} {height}\n255\n".encode("ascii") + preview.tobytes()
    )
    report = {
        "boundary_exact_against_ground_truth": boundary_exact,
        "frame_count": n_frames,
        "layer_count": n_layers,
        "resolution": [width, height],
        "jump_threshold": {
            "relative": MASK_JUMP_RELATIVE_THRESHOLD,
            "minimum_pixels": MASK_JUMP_MIN_PIXELS,
        },
        "jump_events": jump_rows,
        "area_sequence_file": "mask_area_sequence.csv",
        "mask_index_file": "mask_index.npy",
    }
    write_json(out / "mask_report.json", report)
    return report
