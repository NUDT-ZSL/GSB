"""端到端归档流水线：一次运行产出全部影像与报告。

写入策略：所有产物先写到输出目录旁的临时目录，全部成功后原子
替换目标目录，任何业务错误都不会留下半成品归档。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile

import numpy as np
from PIL import Image

from . import artifacts as artifact_mod
from . import codec as codec_mod
from . import metrics as metric_mod
from .config import load_config
from .errors import ERR_DIMENSION, require
from .generator import SampleParams, generate_sample
from .reencode import incremental_reencode
from .registration import inject_outliers, register_and_fuse
from .selection import rank_combinations, validate_thresholds


def _save_png(path: str, image: np.ndarray) -> None:
    Image.fromarray(image).save(path, format="PNG")


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dump_json(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def run_pipeline(config_path: str | None = None,
                 overrides: dict | None = None) -> dict:
    if isinstance(config_path, dict):
        config = load_config(None, config_path if overrides is None else
                             {**config_path, **overrides})
    else:
        config = load_config(config_path, overrides)
    validate_thresholds(config["thresholds"])
    for spec in config["encoding"]:
        codec_mod.validate_encoding_spec(spec)

    output_dir = config["output_dir"]
    parent = os.path.abspath(os.path.dirname(output_dir) or ".")
    os.makedirs(parent, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".dental_staging_", dir=parent)
    try:
        return _execute(config, staging, output_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _execute(config: dict, staging: str, output_dir: str) -> dict:
    sample_dir = os.path.join(staging, "samples")
    encode_dir = os.path.join(staging, "encoded")
    report_dir = os.path.join(staging, "reports")
    os.makedirs(sample_dir)
    os.makedirs(encode_dir)
    os.makedirs(report_dir)

    params = SampleParams(**config["sample"])
    sample = generate_sample(config["seed"], params)

    _save_png(os.path.join(sample_dir, "intraoral_photo.png"), sample.photo)
    _save_png(os.path.join(sample_dir, "denture_design.png"), sample.design)
    _save_png(os.path.join(sample_dir, "prep_edge_mask.png"),
              (sample.edge_mask * 30).clip(0, 255).astype(np.uint8))
    _dump_json(os.path.join(sample_dir, "analytic_truth.json"), sample.truth)

    out_cfg = config["outlier"]
    shifted_photo_pts, outlier_idx = inject_outliers(
        sample.photo_landmarks, out_cfg["count"], out_cfg["magnitude_px"],
        out_cfg["seed"])

    registration = register_and_fuse(
        sample.design, sample.photo, sample.design_edge_mask, sample.edge_mask,
        sample.design_landmarks, shifted_photo_pts, outlier_idx)

    fused = registration.fused_image
    fused_mask = registration.fused_edge_mask
    require(fused_mask.shape == fused.shape[:2], ERR_DIMENSION,
            "融合掩码尺寸与归档底图不符")
    _save_png(os.path.join(sample_dir, "fused_archive_base.png"), fused)
    _save_png(os.path.join(sample_dir, "fused_edge_mask.png"),
              (fused_mask * 30).clip(0, 255).astype(np.uint8))
    _dump_json(os.path.join(report_dir, "registration.json"), {
        "affine_design_to_photo": np.round(registration.matrix, 8).tolist(),
        "inverse_affine": np.round(registration.inv_matrix, 8).tolist(),
        "residual_stats": registration.residual_stats,
        "outlier_indices": registration.outlier_indices,
        "mask_shape": list(fused_mask.shape),
        "base_shape": list(fused.shape),
        "pixel_grid_aligned": True,
    })

    metric_mask = registration.photo_edge_mask
    zone_map, zone_counts = metric_mod.build_zones(metric_mask, fused)
    true_polylines = [np.asarray(p) for p in sample.truth["prep_polylines_photo"]]

    combo_reports = []
    volume_rows = []
    for spec in config["encoding"]:
        result = codec_mod.encode_decode(fused, spec, encode_dir)
        decoded_polylines = metric_mod.extract_edge_polylines(
            result.decoded, metric_mask)
        deviation = metric_mod.edge_normal_deviation(
            true_polylines, decoded_polylines)
        zones = metric_mod.zone_metrics(fused, result.decoded, zone_map)
        blocks = artifact_mod.locate_block_artifacts(fused, result.decoded,
                                                     metric_mask, result.fmt)
        ringing = artifact_mod.locate_ringing(fused, result.decoded, metric_mask)
        region_summary = artifact_mod.summarize_by_region(blocks, ringing)

        combo_reports.append({
            "combo_id": result.combo_id,
            "format": result.fmt,
            "params": result.params,
            "byte_size": result.byte_size,
            "file_sha256": _sha256(result.path),
            "mse": round(result.mse, 6),
            "max_abs_error": result.max_abs_error,
            "edge_deviation": deviation,
            "zone_metrics": zones,
            "block_artifact_count": len(blocks),
            "ringing_band_count": len(ringing),
            "artifact_region_summary": region_summary,
        })
        volume_rows.append({
            "combo_id": result.combo_id,
            "format": result.fmt,
            "params": result.params,
            "byte_size": result.byte_size,
            "mse": round(result.mse, 6),
            "max_abs_error": result.max_abs_error,
        })
        _dump_json(os.path.join(report_dir, f"artifacts_{result.combo_id}.json"), {
            "combo_id": result.combo_id,
            "block_boundary_records": blocks,
            "ringing_band_records": ringing,
            "region_summary": region_summary,
        })
        np.savez_compressed(
            os.path.join(report_dir, f"pixel_error_{result.combo_id}.npz"),
            pixel_error=result.pixel_errors)

    _dump_json(os.path.join(report_dir, "volume_table.json"),
               {"combinations": volume_rows})
    _dump_json(os.path.join(report_dir, "edge_and_zone_report.json"),
               {"zone_pixel_counts": zone_counts,
                "combinations": [
                    {"combo_id": r["combo_id"],
                     "edge_deviation": r["edge_deviation"],
                     "zone_metrics": r["zone_metrics"]}
                    for r in combo_reports]})

    decision = rank_combinations(combo_reports, config["thresholds"])
    _dump_json(os.path.join(report_dir, "selection_decision.json"), decision)

    inc_cfg = dict(config["incremental"])
    inc_spec = {"format": inc_cfg.pop("format"), "quality": inc_cfg["quality"]}
    modified = fused.copy()
    x, y, w, h = inc_cfg["rect_xywh"]
    modified[y:y + h, x:x + w] = np.clip(
        modified[y:y + h, x:x + w].astype(np.int16) + 25, 0, 255).astype(np.uint8)
    inc = incremental_reencode(fused, modified, inc_spec, inc_cfg["rect_xywh"])
    _save_png(os.path.join(report_dir, "incremental_diff_mask.png"),
              (inc.diff_mask * 255).astype(np.uint8))
    _dump_json(os.path.join(report_dir, "incremental_reencode.json"), {
        "spec": inc_spec,
        "modified_rect_xywh": inc.modified_rect_xywh,
        "block_aligned_rect_xywh": inc.block_aligned_rect_xywh,
        "touched_block_rows": inc.touched_block_rows,
        "touched_block_cols": inc.touched_block_cols,
        "identical_to_full_reencode": inc.identical,
        "mismatch_pixels": inc.mismatch_pixels,
        "max_abs_diff": inc.max_abs_diff,
    })

    _dump_json(os.path.join(staging, "run_manifest.json"), {
        "config": config,
        "outputs": sorted(_walk_files(staging)),
    })

    final_dir = os.path.abspath(output_dir)
    if os.path.exists(final_dir):
        shutil.rmtree(final_dir)
    os.replace(staging, final_dir)
    return {"output_dir": final_dir,
            "decision": decision,
            "incremental_identical": inc.identical,
            "combo_count": len(combo_reports)}
def _walk_files(root: str):
    for base, _, files in os.walk(root):
        for name in files:
            yield os.path.relpath(os.path.join(base, name), root)
