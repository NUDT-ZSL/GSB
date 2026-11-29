"""Layer texture activity and distortion-sensitivity measurements."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np

from .transform import (
    block_coordinates,
    dequantize,
    forward_wht,
    inverse_wht,
    quantize,
)
from .util import ensure_dir, read_json, write_json


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _activity_for_frame(
    image: np.ndarray,
    mask: np.ndarray,
    block_size: int,
) -> tuple[float, float, float, float, int]:
    if not mask.any():
        return 0.0, 0.0, 0.0, 0.0, 0
    values = image.astype(np.float64)
    gradient = np.zeros(mask.shape, dtype=np.float64)
    horizontal = np.abs(np.diff(values, axis=1)).mean(axis=2)
    vertical = np.abs(np.diff(values, axis=0)).mean(axis=2)
    gradient[:, :-1] += horizontal
    gradient[:-1, :] += vertical
    gradient *= 0.5
    activity = float(np.mean(gradient[mask]))

    ac_energy_sum = 0.0
    ac_count = 0
    quant_error_sum = 0.0
    quant_error_count = 0
    reference_qstep = 16
    for y, x in block_coordinates(mask, block_size):
        block = values[y : y + block_size, x : x + block_size]
        block_mask = mask[y : y + block_size, x : x + block_size]
        if block.shape[0] != block_size or block.shape[1] != block_size:
            continue
        for channel in range(block.shape[2]):
            channel_block = block[..., channel]
            dc = float(np.mean(channel_block[block_mask]))
            residual = channel_block - dc
            coefficients = forward_wht(np.rint(residual).astype(np.int32)).astype(np.float64)
            ac = coefficients.copy()
            ac[0, 0] = 0.0
            ac_energy_sum += float(np.sum(ac * ac))
            ac_count += 3 * 63
            quantized = quantize(coefficients, reference_qstep)
            reconstructed = (
                inverse_wht(dequantize(quantized, reference_qstep)).astype(np.float64)
                + dc
            )
            error = reconstructed[block_mask] - channel_block[block_mask]
            quant_error_sum += float(np.sum(error * error))
            quant_error_count += int(np.count_nonzero(block_mask))
    ac_rms = float(np.sqrt(ac_energy_sum / max(1, ac_count)))
    reference_quant_mse = quant_error_sum / max(1, quant_error_count)
    sensitivity = float(reference_quant_mse / (255.0 * 255.0))
    return activity, ac_rms, reference_quant_mse, sensitivity, int(np.count_nonzero(mask))


def analyze_project(project_dir: str | Path, output_dir: str | Path) -> dict[str, Any]:
    project_path = Path(project_dir)
    out = ensure_dir(output_dir)
    layout = read_json(project_path / "layout.json")
    masks = np.load(project_path / "ground_truth" / "masks.npy", allow_pickle=False)
    targets = np.load(project_path / "layer_targets.npy", allow_pickle=False)
    block_size = int(layout.get("block_size", 8))
    frame_rows: list[dict[str, Any]] = []
    per_frame: dict[tuple[int, int], dict[str, Any]] = {}

    for frame in layout["frames"]:
        frame_index = int(frame["frame_index"])
        timestamp = int(frame["timestamp_ms"])
        shot_id = int(frame["shot_id"])
        for layer_index, layer in enumerate(layout["layers"]):
            layer_id = int(layer["layer_id"])
            activity, ac_rms, reference_quant_mse, sensitivity, count = _activity_for_frame(
                targets[frame_index, layer_index],
                masks[frame_index, layer_index],
                block_size,
            )
            row = {
                "frame_index": frame_index,
                "timestamp_ms": timestamp,
                "shot_id": shot_id,
                "layer_id": layer_id,
                "layer_name": layer["name"],
                "visible_pixels": count,
                "texture_activity": f"{activity:.9f}",
                "ac_rms": f"{ac_rms:.9f}",
                "reference_quant_mse": f"{reference_quant_mse:.9f}",
                "distortion_sensitivity": f"{sensitivity:.12f}",
            }
            frame_rows.append(row)
            per_frame[(layer_id, frame_index)] = {
                "activity": activity,
                "ac_rms": ac_rms,
                "reference_quant_mse": reference_quant_mse,
                "sensitivity": sensitivity,
                "count": count,
            }

    _write_csv(
        out / "activity_frames.csv",
        [
            "frame_index",
            "timestamp_ms",
            "shot_id",
            "layer_id",
            "layer_name",
            "visible_pixels",
            "texture_activity",
            "ac_rms",
            "reference_quant_mse",
            "distortion_sensitivity",
        ],
        frame_rows,
    )

    shot_rows: list[dict[str, Any]] = []
    shot_json: list[dict[str, Any]] = []
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        for shot in layout["shots"]:
            shot_id = int(shot["shot_id"])
            values = [
                per_frame[(layer_id, frame_index)]
                for frame_index in range(
                    int(shot["start_frame"]), int(shot["end_frame"]) + 1
                )
            ]
            weights = np.asarray([item["count"] for item in values], dtype=np.float64)
            total_pixels = int(weights.sum())
            if total_pixels > 0:
                activity = float(
                    np.average(
                        np.asarray([item["activity"] for item in values]),
                        weights=weights,
                    )
                )
                ac_rms = float(
                    np.average(
                        np.asarray([item["ac_rms"] for item in values]),
                        weights=weights,
                    )
                )
                sensitivity = float(
                    np.average(
                        np.asarray([item["sensitivity"] for item in values]),
                        weights=weights,
                    )
                )
                reference_quant_mse = float(
                    np.average(
                        np.asarray(
                            [item["reference_quant_mse"] for item in values]
                        ),
                        weights=weights,
                    )
                )
            else:
                activity = ac_rms = reference_quant_mse = sensitivity = 0.0
            row = {
                "layer_id": layer_id,
                "layer_name": layer["name"],
                "shot_id": shot_id,
                "frame_start": int(shot["start_frame"]),
                "frame_end": int(shot["end_frame"]),
                "visible_pixels": total_pixels,
                "texture_activity": f"{activity:.9f}",
                "ac_rms": f"{ac_rms:.9f}",
                "reference_quant_mse": f"{reference_quant_mse:.9f}",
                "distortion_sensitivity": f"{sensitivity:.12f}",
            }
            shot_rows.append(row)
            shot_json.append(
                {
                    "layer_id": layer_id,
                    "layer_name": layer["name"],
                    "shot_id": shot_id,
                    "visible_pixels": total_pixels,
                    "texture_activity": activity,
                    "ac_rms": ac_rms,
                    "reference_quant_mse": reference_quant_mse,
                    "distortion_sensitivity": sensitivity,
                }
            )
    _write_csv(
        out / "activity_shots.csv",
        [
            "layer_id",
            "layer_name",
            "shot_id",
            "frame_start",
            "frame_end",
            "visible_pixels",
            "texture_activity",
            "ac_rms",
            "reference_quant_mse",
            "distortion_sensitivity",
        ],
        shot_rows,
    )

    by_layer = {}
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        rows = [row for row in shot_json if row["layer_id"] == layer_id]
        weight = sum(row["distortion_sensitivity"] * max(1, row["visible_pixels"]) for row in rows)
        by_layer[str(layer_id)] = {
            "name": layer["name"],
            "sensitivity_weight": weight,
            "shots": rows,
        }
    report = {
        "block_transform": "8x8 integer Walsh-Hadamard; AC excludes DC",
        "texture_activity_definition": "mean masked luma gradient magnitude",
        "reference_quantization": {"qstep": 16, "inverse": "integer WHT inverse"},
        "distortion_sensitivity_definition": (
            "reference-qstep reconstruction MSE / 255^2, visible-pixel weighted"
        ),
        "layers": by_layer,
    }
    write_json(out / "activity_report.json", report)
    return report
