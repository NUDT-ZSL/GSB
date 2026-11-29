"""Independent acceptance checks across masks, RD allocation, and re-encoding."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from .generator import rasterize_layout
from .util import read_json, write_json


def _reference_transform(points: Any, camera: dict[str, Any]) -> np.ndarray:
    pts = np.asarray(points, dtype=np.float64)
    theta = np.deg2rad(float(camera["rotation_deg"]))
    cosine = np.cos(theta)
    sine = np.sin(theta)
    cx = float(camera["center_x"])
    cy = float(camera["center_y"])
    scale = float(camera["scale"])
    x = scale * (cosine * (pts[:, 0] - cx) - sine * (pts[:, 1] - cy))
    y = scale * (sine * (pts[:, 0] - cx) + cosine * (pts[:, 1] - cy))
    x += cx + float(camera["tx"])
    y += cy + float(camera["ty"])
    return np.stack((x, y), axis=1)


def _reference_point_fill(points: np.ndarray, width: int, height: int) -> np.ndarray:
    """Independent vectorized ray-crossing polygon reference."""

    filled = np.zeros((height, width), dtype=bool)
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 3:
        return filled
    y_min = max(0, int(np.floor(np.min(pts[:, 1]) - 0.5)))
    y_max = min(height - 1, int(np.ceil(np.max(pts[:, 1]) - 0.5)))
    x_min = max(0, int(np.floor(np.min(pts[:, 0]) - 0.5)))
    x_max = min(width - 1, int(np.ceil(np.max(pts[:, 0]) - 0.5)))
    if y_max < y_min or x_max < x_min:
        return filled
    x_centres = np.arange(x_min, x_max + 1, dtype=np.float64)[None, :] + 0.5
    y_centres = np.arange(y_min, y_max + 1, dtype=np.float64)[:, None] + 0.5
    inside = np.zeros((y_max - y_min + 1, x_max - x_min + 1), dtype=bool)
    for index in range(len(pts)):
        x0, y0 = pts[index]
        x1, y1 = pts[(index + 1) % len(pts)]
        if y0 == y1:
            continue
        crosses = (y0 > y_centres) != (y1 > y_centres)
        intersection = x0 + (y_centres - y0) * (x1 - x0) / (y1 - y0)
        inside ^= crosses & (x_centres < intersection)
    filled[y_min : y_max + 1, x_min : x_max + 1] = inside
    return filled


def _reference_masks(layout: dict[str, Any]) -> np.ndarray:
    width = int(layout["width"])
    height = int(layout["height"])
    masks = np.zeros(
        (len(layout["frames"]), len(layout["layers"]), height, width), dtype=bool
    )
    for frame in layout["frames"]:
        frame_index = int(frame["frame_index"])
        for layer_index, layer in enumerate(layout["layers"]):
            for polygon in layer["polygons"]:
                window = polygon.get("visible_window")
                if window is not None and not (
                    int(window[0]) <= frame_index <= int(window[1])
                ):
                    continue
                screen_points = _reference_transform(polygon["points"], frame["camera"])
                masks[frame_index, layer_index] |= _reference_point_fill(
                    screen_points, width, height
                )
    return masks


def _reference_hadamard8() -> np.ndarray:
    matrix = np.asarray([[1]], dtype=np.int64)
    while matrix.shape[0] < 8:
        matrix = np.block([[matrix, matrix], [matrix, -matrix]])
    return matrix


def _reference_decode_stream(path: str | Path) -> tuple[np.ndarray, dict[str, Any]]:
    """Parse and decode a WPL1 file without using the production codec."""

    raw = Path(path).read_bytes()
    if raw[:4] != b"WPL1":
        raise ValueError("bad magic")
    header_len = struct.unpack("<I", raw[4:8])[0]
    pps = json.loads(raw[8 : 8 + header_len].decode("utf-8"))
    offset = 8 + header_len
    mask_blob = raw[offset : offset + int(pps["mask_blob_bytes"])]
    offset += int(pps["mask_blob_bytes"])
    payload_blob = raw[offset : offset + int(pps["payload_blob_bytes"])]
    width = int(pps["width"])
    height = int(pps["height"])
    block_size = int(pps["block_size"])
    packed = np.frombuffer(zlib.decompress(mask_blob), dtype=np.uint8)
    mask = np.unpackbits(packed)[: height * width].reshape(height, width).astype(bool)
    coordinates = [
        (y, x)
        for y in range(0, height, block_size)
        for x in range(0, width, block_size)
        if mask[y : y + block_size, x : x + block_size].any()
    ]
    payload = zlib.decompress(payload_blob)
    if len(coordinates) != int(pps["block_count"]):
        raise ValueError("reference block count mismatch")
    palette_indices = np.frombuffer(payload[: len(coordinates)], dtype=np.uint8)
    coefficient_count = len(coordinates) * 3 * block_size * block_size
    coefficients = np.frombuffer(
        payload[len(coordinates) :],
        dtype="<i2",
        count=coefficient_count,
    ).reshape(len(coordinates), 3, block_size, block_size)
    hadamard = _reference_hadamard8()
    palette = np.asarray([entry["rgb"] for entry in pps["palette"]], dtype=np.int32)
    image = np.zeros((height, width, 3), dtype=np.uint8)
    qstep = int(pps["qstep"])
    for index, (y, x) in enumerate(coordinates):
        for channel in range(3):
            dequantized = coefficients[index, channel].astype(np.int64) * qstep
            residual = np.rint(
                hadamard.T @ dequantized @ hadamard
                / float(block_size * block_size)
            )
            block = residual + palette[int(palette_indices[index]), channel]
            decoded = np.clip(np.rint(block), 0, 255).astype(np.uint8)
            image[y : y + block_size, x : x + block_size, channel] = decoded
    return image * mask[..., None].astype(np.uint8), pps


def _read_candidate_table(path: Path) -> dict[tuple[int, int], list[dict[str, Any]]]:
    import csv

    table: dict[tuple[int, int], list[dict[str, Any]]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (int(row["layer_id"]), int(row["shot_id"]))
            table.setdefault(key, []).append(
                {
                    "qstep": int(row["qstep"]),
                    "bytes": int(row["bytes"]),
                    "mse": float(row["mse"]),
                    "quality_ok": bool(int(row["quality_ok"])),
                }
            )
    return table


def verify_all(root: str | Path) -> dict[str, Any]:
    root_path = Path(root)
    project = root_path / "project"
    base = root_path / "outputs" / "base"
    revised = root_path / "outputs" / "revised"
    layout = read_json(project / "layout.json")
    checks: dict[str, Any] = {}

    truth_masks = np.load(project / "ground_truth" / "masks.npy", allow_pickle=False)
    raster_masks, _ = rasterize_layout(layout)
    reference_masks = _reference_masks(layout)
    mask_mismatch = int(np.count_nonzero(raster_masks != truth_masks))
    reference_mismatch = int(np.count_nonzero(reference_masks != truth_masks))
    implementation_vs_reference = int(np.count_nonzero(raster_masks != reference_masks))
    checks["mask_boundary_reference"] = {
        "pass": mask_mismatch == 0
        and reference_mismatch == 0
        and implementation_vs_reference == 0,
        "implementation_vs_ground_truth_mismatched_pixels": mask_mismatch,
        "independent_reference_vs_ground_truth_mismatched_pixels": reference_mismatch,
        "implementation_vs_independent_reference_mismatched_pixels": implementation_vs_reference,
        "reference_method": "vectorized half-open ray crossing at pixel centres",
    }

    plan = read_json(base / "rate" / "budget_plan.json")
    candidates = _read_candidate_table(base / "rate" / "candidates.csv")
    selected = plan["selected"]
    lam = float(plan["lambda"])
    allocation_quality = True
    allocation_budget = int(plan["allocated_bytes"]) <= int(plan["budget_bytes"])
    lagrangian_grid = True
    allocation_errors: list[dict[str, Any]] = []
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        for shot in layout["shots"]:
            shot_id = int(shot["shot_id"])
            key = (layer_id, shot_id)
            chosen = selected[str(layer_id)][str(shot_id)]
            chosen_row = next(
                row for row in candidates[key] if row["qstep"] == int(chosen["qstep"])
            )
            if not chosen_row["quality_ok"]:
                allocation_quality = False
                allocation_errors.append(
                    {"cell": key, "error": "selected candidate failed quality floor"}
                )
            feasible = [row for row in candidates[key] if row["quality_ok"]]
            best_cost = min(
                row["mse"] + lam * row["bytes"] for row in feasible
            )
            chosen_cost = chosen_row["mse"] + lam * chosen_row["bytes"]
            if chosen_cost > best_cost + 1e-6:
                lagrangian_grid = False
                allocation_errors.append(
                    {
                        "cell": key,
                        "error": "selected qstep is not Lagrangian-optimal",
                        "chosen_cost": chosen_cost,
                        "best_cost": best_cost,
                    }
                )
    checks["rate_allocation"] = {
        "pass": allocation_budget and allocation_quality and lagrangian_grid,
        "budget": int(plan["budget_bytes"]),
        "allocated": int(plan["allocated_bytes"]),
        "within_budget": allocation_budget,
        "quality_constraints_satisfied": allocation_quality,
        "lagrangian_optimal_on_candidate_grid": lagrangian_grid,
        "errors": allocation_errors,
    }

    manifest = read_json(base / "stream_manifest.json")["streams"]
    decoded_layers = np.load(
        base / "decode" / "decoded_layers.npy", allow_pickle=False
    )
    layer_index = {int(layer["layer_id"]): index for index, layer in enumerate(layout["layers"])}
    stream_independence = True
    stream_errors: list[dict[str, Any]] = []
    required_pps = {
        "layer_id",
        "timestamp_ms",
        "qstep",
        "palette_version",
        "blend_version",
        "palette",
        "mask_blob_bytes",
        "payload_blob_bytes",
    }
    for entry in manifest:
        reference_image, pps = _reference_decode_stream(entry["path"])
        missing = sorted(required_pps - set(pps))
        expected = decoded_layers[
            int(entry["frame_index"]), layer_index[int(entry["layer_id"])]
        ]
        exact = bool(np.array_equal(reference_image, expected))
        if missing or not exact:
            stream_independence = False
            stream_errors.append(
                {
                    "stream": entry["path"],
                    "missing_pps_fields": missing,
                    "matches_base_decode": exact,
                }
            )
    checks["independent_layer_streams"] = {
        "pass": stream_independence,
        "streams_checked": len(manifest),
        "required_pps_fields": sorted(required_pps),
        "reference_method": "independent raw WPL1 parser and inverse integer transform",
        "errors": stream_errors,
    }

    reconstruction = read_json(base / "decode" / "reconstruction_report.json")
    checks["composite_consistency"] = {
        "pass": bool(
            reconstruction["aggregate_vs_isolated_layer_decode_exact"]
            and reconstruction["single_layer_region_consistency"]["exact"]
        ),
        "aggregate_vs_isolated_exact": bool(
            reconstruction["aggregate_vs_isolated_layer_decode_exact"]
        ),
        "single_layer_regions_exact": bool(
            reconstruction["single_layer_region_consistency"]["exact"]
        ),
    }

    revision_report = read_json(revised / "revision_report.json")
    reuse_manifest = read_json(revised / "reuse_manifest.json")
    reused_exact = all(
        bool(entry["bytes_unchanged"])
        for entry in reuse_manifest["entries"]
        if entry["action"] == "reused"
    )
    reused_hash_exact = all(
        entry["base_sha256"] == entry["result_sha256"]
        for entry in reuse_manifest["entries"]
        if entry["action"] == "reused"
    )
    partial = np.load(revised / "decoded_frames_partial.npy", allow_pickle=False)
    full = np.load(revised / "decoded_frames_full.npy", allow_pickle=False)
    partial_full_exact = bool(np.array_equal(partial, full))
    checks["incremental_reencode"] = {
        "pass": bool(
            reused_exact
            and reused_hash_exact
            and partial_full_exact
            and revision_report["partial_vs_full"]["all_pixels_equal"]
        ),
        "reused_streams": reuse_manifest["reused_stream_count"],
        "reencoded_streams": reuse_manifest["reencoded_stream_count"],
        "reused_streams_byte_unchanged": reused_exact and reused_hash_exact,
        "partial_vs_full_pixel_exact": partial_full_exact,
        "first_mismatch": revision_report["partial_vs_full"]["first_mismatch"],
    }

    all_pass = all(bool(item["pass"]) for item in checks.values())
    report = {"all_pass": all_pass, "checks": checks}
    write_json(root_path / "outputs" / "verification.json", report)
    return report
