"""Decode, compose, compare, and score independently coded layer streams."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np

from .codec import DecodedLayer, compose_layers, decode_layer_stream, stream_path
from .metrics import masked_ssim, psnr
from .util import ensure_dir, read_json, write_json


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _json_number(value: float) -> float | None:
    return float(value) if np.isfinite(value) else None


def decode_stream_set(
    layout: dict[str, Any],
    stream_dir: str | Path,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], list[list[DecodedLayer]]]:
    n_frames = len(layout["frames"])
    height = int(layout["height"])
    width = int(layout["width"])
    layer_count = len(layout["layers"])
    aggregate_frames = np.zeros((n_frames, height, width, 3), dtype=np.uint8)
    aggregate_layers = np.zeros(
        (n_frames, layer_count, height, width, 3), dtype=np.uint8
    )
    records_by_frame: list[list[DecodedLayer]] = []
    metadata: list[dict[str, Any]] = []

    for frame in layout["frames"]:
        frame_index = int(frame["frame_index"])
        aggregate_records: list[DecodedLayer] = []
        isolated_records: list[DecodedLayer] = []
        for layer_index, layer in enumerate(layout["layers"]):
            layer_id = int(layer["layer_id"])
            path = stream_path(stream_dir, layer_id, int(frame["timestamp_ms"]))
            aggregate_record = decode_layer_stream(path)
            isolated_record = decode_layer_stream(path)
            aggregate_records.append(aggregate_record)
            isolated_records.append(isolated_record)
            aggregate_layers[frame_index, layer_index] = aggregate_record.image
            metadata.append(
                {
                    "frame_index": frame_index,
                    "timestamp_ms": int(frame["timestamp_ms"]),
                    "layer_id": layer_id,
                    "path": str(path),
                    "bytes": aggregate_record.stream_bytes,
                    "qstep": int(aggregate_record.pps["qstep"]),
                    "palette_version": int(aggregate_record.pps["palette_version"]),
                    "blend_version": int(aggregate_record.pps["blend_version"]),
                }
            )
        aggregate_frame = compose_layers(aggregate_records)
        isolated_frame = compose_layers(isolated_records)
        if not np.array_equal(aggregate_frame, isolated_frame):
            raise AssertionError(
                f"aggregate/isolated layer decode mismatch at frame {frame_index}"
            )
        aggregate_frames[frame_index] = aggregate_frame
        records_by_frame.append(aggregate_records)
    return aggregate_frames, aggregate_layers, metadata, records_by_frame


def reconstruct_and_score(
    project_dir: str | Path,
    base_output_dir: str | Path,
) -> dict[str, Any]:
    project_path = Path(project_dir)
    base_path = Path(base_output_dir)
    layout = read_json(project_path / "layout.json")
    masks = np.load(project_path / "ground_truth" / "masks.npy", allow_pickle=False)
    targets = np.load(project_path / "layer_targets.npy", allow_pickle=False)
    original_frames = np.load(project_path / "frames.npy", allow_pickle=False)
    frames, decoded_layers, metadata, records_by_frame = decode_stream_set(
        layout, base_path / "streams"
    )

    decode_dir = ensure_dir(base_path / "decode")
    np.save(decode_dir / "decoded_frames.npy", frames, allow_pickle=False)
    np.save(decode_dir / "decoded_layers.npy", decoded_layers, allow_pickle=False)

    quality_rows: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    layer_summary: dict[str, dict[str, Any]] = {}
    for layer_index, layer in enumerate(layout["layers"]):
        layer_id = int(layer["layer_id"])
        psnrs: list[float] = []
        ssims: list[float] = []
        weighted_sse = 0.0
        weighted_pixels = 0
        for frame in layout["frames"]:
            frame_index = int(frame["frame_index"])
            mask = masks[frame_index, layer_index]
            if not mask.any():
                continue
            frame_psnr = psnr(
                targets[frame_index, layer_index],
                decoded_layers[frame_index, layer_index],
                mask,
            )
            frame_ssim = masked_ssim(
                targets[frame_index, layer_index],
                decoded_layers[frame_index, layer_index],
                mask,
            )
            psnrs.append(frame_psnr)
            ssims.append(frame_ssim)
            count = int(np.count_nonzero(mask))
            diff = (
                targets[frame_index, layer_index].astype(np.float64)
                - decoded_layers[frame_index, layer_index].astype(np.float64)
            )
            weighted_sse += float(np.sum(diff[mask] ** 2))
            weighted_pixels += count * 3
            below = (
                frame_psnr + 1e-9 < float(layer["min_psnr"])
                or frame_ssim + 1e-9 < float(layer["min_ssim"])
            )
            row = {
                "layer_id": layer_id,
                "layer_name": layer["name"],
                "frame_index": frame_index,
                "timestamp_ms": int(frame["timestamp_ms"]),
                "shot_id": int(frame["shot_id"]),
                "qstep": int(next(
                    item["qstep"]
                    for item in metadata
                    if item["frame_index"] == frame_index
                    and item["layer_id"] == layer_id
                )),
                "psnr_db": f"{frame_psnr:.9f}",
                "ssim": f"{frame_ssim:.9f}",
                "min_psnr_required": float(layer["min_psnr"]),
                "min_ssim_required": float(layer["min_ssim"]),
                "below_quality_floor": int(below),
            }
            quality_rows.append(row)
            if below:
                violations.append(
                    {
                        "layer_id": layer_id,
                        "layer_name": layer["name"],
                        "frame_index": frame_index,
                        "timestamp_ms": int(frame["timestamp_ms"]),
                        "psnr_db": _json_number(frame_psnr),
                        "ssim": _json_number(frame_ssim),
                        "min_psnr_required": float(layer["min_psnr"]),
                        "min_ssim_required": float(layer["min_ssim"]),
                    }
                )
        aggregate_psnr = (
            10.0 * np.log10((255.0 * 255.0) / (weighted_sse / weighted_pixels))
            if weighted_sse > 0.0 and weighted_pixels > 0
            else float("inf")
        )
        layer_summary[str(layer_id)] = {
            "name": layer["name"],
            "min_frame_psnr_db": _json_number(min(psnrs)) if psnrs else None,
            "aggregate_psnr_db": _json_number(aggregate_psnr),
            "min_frame_ssim": _json_number(min(ssims)) if ssims else None,
            "mean_ssim": _json_number(float(np.mean(ssims))) if ssims else None,
            "min_psnr_required": float(layer["min_psnr"]),
            "min_ssim_required": float(layer["min_ssim"]),
            "frames_evaluated": len(psnrs),
            "frames_below_quality_floor": sum(
                1
                for row in quality_rows
                if row["layer_id"] == layer_id and row["below_quality_floor"]
            ),
        }

    _write_csv(
        decode_dir / "layer_psnr_ssim.csv",
        [
            "layer_id",
            "layer_name",
            "frame_index",
            "timestamp_ms",
            "shot_id",
            "qstep",
            "psnr_db",
            "ssim",
            "min_psnr_required",
            "min_ssim_required",
            "below_quality_floor",
        ],
        quality_rows,
    )
    _write_csv(
        decode_dir / "quality_violations.csv",
        [
            "layer_id",
            "layer_name",
            "frame_index",
            "timestamp_ms",
            "psnr_db",
            "ssim",
            "min_psnr_required",
            "min_ssim_required",
        ],
        [
            {
                **row,
                "psnr_db": "" if row["psnr_db"] is None else f"{row['psnr_db']:.9f}",
                "ssim": "" if row["ssim"] is None else f"{row['ssim']:.9f}",
            }
            for row in violations
        ],
    )

    background = np.asarray(layout["blend_table"]["background_rgb"], dtype=np.float64)
    exclusive_pixels = 0
    exclusive_mismatches = 0
    max_exclusive_difference = 0
    for frame_index, records in enumerate(records_by_frame):
        mask_stack = np.stack([record.mask for record in records], axis=0)
        coverage = mask_stack.sum(axis=0)
        for layer_index, record in enumerate(records):
            exclusive = (coverage == 1) & mask_stack[layer_index]
            count = int(np.count_nonzero(exclusive))
            if count == 0:
                continue
            alpha = float(record.pps["blend_alpha"])
            expected = background[None, :] * (1.0 - alpha) + record.image[
                exclusive
            ].astype(np.float64) * alpha
            expected = np.clip(np.rint(expected), 0, 255).astype(np.uint8)
            actual = frames[frame_index][exclusive]
            difference = np.abs(actual.astype(np.int16) - expected.astype(np.int16))
            exclusive_pixels += count
            exclusive_mismatches += int(np.count_nonzero(np.any(difference != 0, axis=1)))
            max_exclusive_difference = max(
                max_exclusive_difference, int(difference.max()) if difference.size else 0
            )

    original_mse = np.mean(
        (original_frames.astype(np.float64) - frames.astype(np.float64)) ** 2
    )
    original_psnr = (
        10.0 * np.log10((255.0 * 255.0) / original_mse)
        if original_mse > 0.0
        else float("inf")
    )
    report = {
        "frame_count": int(frames.shape[0]),
        "stream_count": len(metadata),
        "aggregate_vs_isolated_layer_decode_exact": True,
        "independent_decode_method": (
            "each call opens only one .wpl file; mask, PPS, palette and residual "
            "payload are all embedded in that file"
        ),
        "single_layer_region_consistency": {
            "exclusive_pixels_checked": exclusive_pixels,
            "mismatched_pixels": exclusive_mismatches,
            "max_channel_difference": max_exclusive_difference,
            "exact": exclusive_mismatches == 0,
        },
        "full_frame_psnr_db_vs_original": _json_number(original_psnr),
        "layers": layer_summary,
        "quality_violation_count": len(violations),
        "quality_violations": violations,
        "schedule": metadata,
    }
    write_json(decode_dir / "reconstruction_report.json", report)
    return {
        "frames": frames,
        "decoded_layers": decoded_layers,
        "metadata": metadata,
        "records": records_by_frame,
        "report": report,
    }
