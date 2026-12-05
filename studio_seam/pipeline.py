"""End-to-end processing chain for one local fixture/description."""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_DB, DEFAULT_DESCRIPTION
from .curves import normalize_curve_params, params_hash, tone_curve
from .diagnostics import attribute_boundary, measure_boundary, score_attribution
from .geometry import load_json, resolve_asset, validate_geometry
from .io_utils import (
    canonical_json_bytes,
    ensure_directory,
    load_rgb_image,
    save_gray_image,
    save_npy,
    save_rgb_image,
    sha256_file,
    write_csv,
    write_json,
)


@dataclass
class PipelineResult:
    description: dict[str, Any]
    description_path: Path
    seed: int
    geometry: dict[str, Any]
    raw_rgb: np.ndarray
    gain: np.ndarray
    corrected_rgb: np.ndarray
    corrected_luma: np.ndarray
    mapped_luma: np.ndarray
    gain_details: list[dict[str, Any]]
    correction_checks: list[dict[str, Any]]
    correction_summary: dict[str, Any]
    mapping_records: list[dict[str, Any]]
    seam_records: list[dict[str, Any]]
    attribution_records: list[dict[str, Any]]
    truth_score: dict[str, Any]
    input_paths: dict[str, Path] = field(default_factory=dict)
    output_dir: Path | None = None
    run_id: str = "pipeline-run"


def rgb_to_luminance(rgb: np.ndarray) -> np.ndarray:
    weights = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)
    return np.tensordot(rgb.astype(np.float64), weights, axes=([-1], [0]))


def _resolve_description_path(description_path: str | Path) -> Path:
    path = Path(description_path)
    if path.exists():
        return path.resolve()
    repo_root = Path(__file__).resolve().parent.parent
    candidate = repo_root / path
    if candidate.exists():
        return candidate.resolve()
    return path.resolve()


def run_pipeline(
    description_path: str | Path = DEFAULT_DESCRIPTION,
    output_dir: str | Path | None = None,
    *,
    description: dict[str, Any] | None = None,
    seed: int | None = None,
    run_id: str = "pipeline-run",
    write_outputs: bool = True,
    persist_db: bool = False,
    db_path: str | Path = DEFAULT_DB,
    fresh_db: bool = False,
) -> PipelineResult:
    """Run validation, flat-field correction, block mapping and attribution."""
    desc_path = _resolve_description_path(description_path)
    source_description = description if description is not None else load_json(desc_path)
    desc = copy.deepcopy(source_description)
    effective_seed = int(seed if seed is not None else desc.get("seed", 0))

    frame_path = resolve_asset(desc_path, desc["frame"]["path"])
    gain_path = resolve_asset(desc_path, desc["gain_field"]["path"])
    raw_rgb = load_rgb_image(frame_path)
    gain = np.load(gain_path, allow_pickle=False)
    if not isinstance(gain, np.ndarray):
        raise TypeError("vignette gain field must be a NumPy array")
    gain = gain.astype(np.float64, copy=False)

    geometry = validate_geometry(desc, (raw_rgb.shape[1], raw_rgb.shape[0]),
                                 gain.shape)
    if not geometry["processing_allowed"]:
        report_path = None
        if output_dir is not None:
            report_path = write_json(Path(output_dir) / "geometry_validation.json", geometry)
        raise RuntimeError(
            f"geometry validation failed: status={geometry['status']}; "
            f"report={report_path or 'not written'}"
        )

    reference = desc.get("reference", {})
    tolerance = float(reference.get("correction_tolerance", 0.02))
    width = geometry["frame"]["width"]
    height = geometry["frame"]["height"]
    center_roi = reference.get("center_roi", [width // 2 - 80, height // 2 - 80,
                                             width // 2 + 80, height // 2 + 80])
    cx0, cy0, cx1, cy1 = [int(value) for value in center_roi]
    cx0, cy0 = max(0, cx0), max(0, cy0)
    cx1, cy1 = min(width, cx1), min(height, cy1)

    raw_float = raw_rgb.astype(np.float64) / 255.0
    raw_luma = rgb_to_luminance(raw_float)
    corrected_rgb = raw_float / gain[:, :, None]
    corrected_luma = rgb_to_luminance(corrected_rgb)
    correction_gain = 1.0 / gain
    center_mean = float(corrected_luma[cy0:cy1, cx0:cx1].mean())

    gain_details: list[dict[str, Any]] = []
    correction_checks: list[dict[str, Any]] = []
    for block in geometry["legal_blocks"]:
        y_slice = slice(block["y0"], block["y1"])
        x_slice = slice(block["x0"], block["x1"])
        gain_region = gain[y_slice, x_slice]
        raw_region = raw_luma[y_slice, x_slice]
        corrected_region = corrected_luma[y_slice, x_slice]
        block_mean = float(corrected_region.mean())
        deviation = block_mean - center_mean
        gain_details.append({
            "block_id": block["block_id"],
            "rect": _rect_string(block),
            "pixel_count": int(block["area_px"]),
            "gain_min": float(gain_region.min()),
            "gain_mean": float(gain_region.mean()),
            "gain_max": float(gain_region.max()),
            "correction_gain_mean": float(correction_gain[y_slice, x_slice].mean()),
            "raw_luminance_mean": float(raw_region.mean()),
            "corrected_luminance_mean": block_mean,
            "mean_brightness_multiplier": float(
                corrected_region.mean() / max(raw_region.mean(), 1e-12)
            ),
            "correction_formula": "corrected_luma = decoded_raw_luma / vignette_gain",
        })
        correction_checks.append({
            "block_id": block["block_id"],
            "rect": _rect_string(block),
            "center_roi": [cx0, cy0, cx1, cy1],
            "center_mean": center_mean,
            "block_mean": block_mean,
            "deviation_vs_center": float(deviation),
            "abs_deviation": abs(float(deviation)),
            "tolerance": tolerance,
            "passed": bool(abs(deviation) <= tolerance),
        })

    max_abs_deviation = max(row["abs_deviation"] for row in correction_checks)
    correction_summary = {
        "center_roi": [cx0, cy0, cx1, cy1],
        "center_mean": center_mean,
        "tolerance": tolerance,
        "max_abs_block_center_deviation": float(max_abs_deviation),
        "all_blocks_passed": bool(all(row["passed"] for row in correction_checks)),
        "block_count": len(correction_checks),
    }

    mapped_luma = np.full(corrected_luma.shape, np.nan, dtype=np.float64)
    mapping_records: list[dict[str, Any]] = []
    for block in geometry["legal_blocks"]:
        params = normalize_curve_params(block["curve"])
        y_slice = slice(block["y0"], block["y1"])
        x_slice = slice(block["x0"], block["x1"])
        source_region = corrected_luma[y_slice, x_slice]
        mapped_region = tone_curve(source_region, params)
        mapped_luma[y_slice, x_slice] = mapped_region
        mapping_records.append({
            "block_id": block["block_id"],
            "parameter_version": block["parameter_version"],
            "curve_family": params["family"],
            "gamma": params["gamma"],
            "attenuation": params["attenuation"],
            "offset": params["offset"],
            "params_hash": params_hash(params),
            "rect": _rect_string(block),
            "pixel_count": int(source_region.size),
            "input_mean": float(source_region.mean()),
            "output_mean": float(mapped_region.mean()),
            "output_min": float(mapped_region.min()),
            "output_max": float(mapped_region.max()),
            "assignment": "only_pixels_in_half_open_block_rect_slice",
        })

    if not np.all(np.isfinite(mapped_luma)):
        raise RuntimeError("block mapping left unmapped or non-finite pixels")

    blocks_by_id = {block["block_id"]: block for block in geometry["legal_blocks"]}
    seam_records: list[dict[str, Any]] = []
    attribution_records: list[dict[str, Any]] = []
    for boundary in geometry["legal_boundaries"]:
        seam = measure_boundary(boundary, blocks_by_id, corrected_luma, mapped_luma)
        attribution = attribute_boundary(seam, reference)
        seam_records.append(seam)
        attribution_records.append(attribution)

    truth_score = score_attribution(attribution_records)

    result = PipelineResult(
        description=desc,
        description_path=desc_path,
        seed=effective_seed,
        geometry=geometry,
        raw_rgb=raw_rgb,
        gain=gain,
        corrected_rgb=corrected_rgb,
        corrected_luma=corrected_luma,
        mapped_luma=mapped_luma,
        gain_details=gain_details,
        correction_checks=correction_checks,
        correction_summary=correction_summary,
        mapping_records=mapping_records,
        seam_records=seam_records,
        attribution_records=attribution_records,
        truth_score=truth_score,
        input_paths={"preview": frame_path, "gain": gain_path,
                     "description": desc_path},
        output_dir=Path(output_dir) if output_dir is not None else None,
        run_id=run_id,
    )

    if output_dir is not None and write_outputs:
        write_result_outputs(result, Path(output_dir))

    if persist_db:
        from .persistence import persist_run
        persist_run(result, db_path, fresh=fresh_db)

    return result


def _rect_string(block: dict[str, Any]) -> str:
    return f"[{block['x0']},{block['y0']},{block['x1']},{block['y1']}]"


def write_result_outputs(result: PipelineResult, output_dir: str | Path) -> Path:
    out = ensure_directory(output_dir)

    write_json(out / "geometry_validation.json", result.geometry)
    write_json(out / "boundary_seams.json", {
        "run_id": result.run_id,
        "seed": result.seed,
        "records": result.seam_records,
    })
    write_json(out / "attribution_review.json", {
        "run_id": result.run_id,
        "seed": result.seed,
        "records": result.attribution_records,
        "truth_score": result.truth_score,
    })
    write_json(out / "attribution_truth_score.json", result.truth_score)
    write_json(out / "correction_summary.json", result.correction_summary)

    write_csv(out / "gain_application_detail.csv", result.gain_details)
    write_csv(out / "block_correction_check.csv", result.correction_checks)
    write_csv(out / "block_mapping_records.csv", result.mapping_records)
    write_csv(out / "boundary_seams.csv", result.seam_records)
    write_csv(out / "attribution_review.csv", result.attribution_records)
    write_csv(out / "reviewed_boundary_list.csv", result.attribution_records)
    curve_reviews = [
        row for row in result.attribution_records
        if row["initial_cause"] == "curve_inconsistency"
        or row["reviewed_cause"] == "curve_inconsistency"
    ]
    write_csv(out / "curve_inconsistency_review.csv", curve_reviews)

    legal_block_rows = []
    for block in result.geometry["legal_blocks"]:
        params = normalize_curve_params(block["curve"])
        legal_block_rows.append({
            "block_id": block["block_id"],
            "rect": _rect_string(block),
            "x0": block["x0"],
            "y0": block["y0"],
            "x1": block["x1"],
            "y1": block["y1"],
            "width_px": block["width"],
            "height_px": block["height"],
            "area_px": block["area_px"],
            "closed": block["closed"],
            "parameter_version": block["parameter_version"],
            "curve_family": params["family"],
            "gamma": params["gamma"],
            "attenuation": params["attenuation"],
            "offset": params["offset"],
            "params_hash": params_hash(params),
        })
    write_csv(out / "legal_blocks.csv", legal_block_rows)

    legal_boundary_rows = []
    for boundary in result.geometry["legal_boundaries"]:
        legal_boundary_rows.append({
            "boundary_id": boundary["boundary_id"],
            "block_a": boundary["block_a"],
            "block_b": boundary["block_b"],
            "orientation": boundary["orientation"],
            "coordinate": boundary["coordinate"],
            "start": boundary["start"],
            "end": boundary["end"],
            "length_px": boundary["length_px"],
            "sample_width_px": boundary["sample_width_px"],
            "threshold": boundary["threshold"],
            "injected_cause": boundary["injected_cause"],
            "injection": boundary.get("injection", {}),
        })
    write_csv(out / "legal_boundaries.csv", legal_boundary_rows)

    invalid_geometry_rows = []
    for block in result.geometry["invalid_blocks"]:
        invalid_geometry_rows.append({
            "record_type": "block",
            "record_id": block["block_id"],
            "rect_or_segment": block.get("rect"),
            "reasons": "; ".join(block["reasons"]),
        })
    for boundary in result.geometry["invalid_boundaries"]:
        invalid_geometry_rows.append({
            "record_type": "boundary",
            "record_id": boundary["boundary_id"],
            "rect_or_segment": "",
            "reasons": "; ".join(boundary["reasons"]),
        })
    write_csv(out / "invalid_geometry.csv", invalid_geometry_rows)

    corrected_rgb_u8 = np.clip(result.corrected_rgb, 0.0, 1.0)
    save_rgb_image(out / "corrected_frame.png", corrected_rgb_u8)
    save_gray_image(out / "mapped_preview.png", result.mapped_luma)
    save_npy(out / "corrected_luminance.npy", result.corrected_luma, dtype=np.float32)
    save_npy(out / "mapped_luminance.npy", result.mapped_luma, dtype=np.float32)

    block_map_dir = ensure_directory(out / "block_maps")
    for block in result.geometry["legal_blocks"]:
        block_map = result.mapped_luma[
            block["y0"]:block["y1"], block["x0"]:block["x1"]
        ]
        block_id = block["block_id"]
        save_npy(block_map_dir / f"{block_id}_mapped_luminance.npy",
                 block_map, dtype=np.float32)
        save_gray_image(block_map_dir / f"{block_id}_mapped.png", block_map)

    np.savez_compressed(
        out / "gain_application_maps.npz",
        illumination_gain=result.gain.astype(np.float32),
        correction_gain=(1.0 / result.gain).astype(np.float32),
    )

    core_files = [
        "corrected_frame.png",
        "corrected_luminance.npy",
        "mapped_luminance.npy",
        "mapped_preview.png",
        "boundary_seams.csv",
        "attribution_review.csv",
        "geometry_validation.json",
    ]
    hashes = {name: sha256_file(out / name) for name in core_files}
    manifest = {
        "schema": "studio-seam-run-manifest/v1",
        "run_id": result.run_id,
        "seed": result.seed,
        "description_path": str(result.description_path),
        "description_sha256": sha256_file(result.description_path)
        if result.description_path.exists() else None,
        "input_paths": {key: str(path) for key, path in result.input_paths.items()},
        "output_file_sha256": hashes,
        "correction_summary": result.correction_summary,
        "geometry_summary": result.geometry["summary"],
        "geometry_status": result.geometry["status"],
        "truth_score": result.truth_score,
        "deterministic_processing": True,
        "canonical_record_bytes_sha256": hashlib.sha256(
            canonical_json_bytes(result.seam_records)
        ).hexdigest(),
    }
    write_json(out / "processing_manifest.json", manifest)
    return out
