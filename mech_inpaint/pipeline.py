"""End-to-end deterministic inpainting pipeline and report writer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import (accuracy, blending, generator, metrics, samples, structural,
               structure, synthesis, util)


@dataclass
class PipelineResult:
    sample: generator.ComponentSample
    field: structure.OrientationField
    patch_records: list
    band: np.ndarray
    synthesized: np.ndarray
    fill_history: list
    structural_result: structural.StructuralResult
    seam: blending.SeamReport
    restored: np.ndarray
    continuity: metrics.ContinuityReport
    accuracy: dict
    version: str


def run_pipeline(sample: generator.ComponentSample) -> PipelineResult:
    # Requirement 1: structure-tensor orientation + annular sample library.
    raw_field = structure.estimate_orientation(sample.damaged)
    field = structure.extrapolate_into_mask(raw_field, sample.mask.copy())
    patch_records, band, centers = samples.build_sample_library(
        sample.damaged, sample.mask, field)

    # Requirement 4 first: structural defects restore geometric edges.
    structural_defect = np.zeros_like(sample.mask)
    for defect in sample.defects:
        if defect["structural"]:
            ys, xs = np.where(sample.mask)
            x0, y0, x1, y1 = defect["bbox"]
            local = np.zeros_like(sample.mask)
            local[y0:y1 + 1, x0:x1 + 1] = True
            structural_defect |= local & sample.mask
    structural_result = structural.structural_inpaint(
        sample.damaged, sample.mask, sample.edges, sample.edge_meta,
        structural_defect if structural_defect.any() else sample.mask)

    # Requirement 2: directional block matching over the remaining texture.
    seed_image = structural_result.image
    synthesized, _, fill_history = synthesis.synthesize(
        seed_image, sample.mask, field, centers, patch_records)

    # Requirement 3: relax block-copy grid, then multi-scale feather blending
    # and seam diagnostics.
    band_for_match = samples.annular_band(sample.mask)
    matched = blending.match_neighbourhood_moments(
        synthesized, sample.mask, band_for_match)
    relaxed = blending.relax_block_grid(
        matched, sample.mask,
        structural_result.edge_continuation, field=field)
    seam = blending.blend_and_analyze(
        sample.damaged, relaxed, sample.mask)
    restored = blending.soften_fill_boundary(
        seam.blended, sample.mask,
        structural_result.edge_continuation)
    seam.blended = restored

    # Requirement 5: LBP/HOG chi-square continuity evaluation.
    continuity = metrics.evaluate_continuity(restored, sample.mask)

    # Requirement 6: analytic ground-truth precision report.
    report = accuracy.build_accuracy_report(
        restored, sample.clean, sample.mask, field, sample,
        structural_result.edge_offset,
        structural_result.edge_continuation, continuity.score)

    version = util.array_sha256(util.to_uint8(restored))[:16]
    return PipelineResult(
        sample=sample,
        field=field,
        patch_records=patch_records,
        band=band,
        synthesized=synthesized,
        fill_history=fill_history,
        structural_result=structural_result,
        seam=seam,
        restored=restored,
        continuity=continuity,
        accuracy=report,
        version=version,
    )


def write_outputs(result: PipelineResult, output_dir: str | Path) -> dict:
    sample = result.sample
    base = Path(output_dir) / sample.component_id
    base.mkdir(parents=True, exist_ok=True)

    util.save_gray(base / "clean.png", sample.clean)
    util.save_gray(base / "damaged.png", sample.damaged)
    util.save_gray(base / "restored.png", result.restored)
    util.save_mask(base / "mask.png", sample.mask)
    util.save_mask(base / "band.png", result.band)
    util.save_mask(base / "boundary.png", result.seam.boundary)
    util.save_mask(base / "seams.png", result.seam.seam_mask)
    util.save_mask(base / "edge_continuation.png",
                   result.structural_result.edge_continuation)
    util.save_gray(base / "gradient_jump.png",
                   np.clip(result.seam.gradient_jump * 6.0, 0, 255))
    util.save_gray(base / "edge_offset.png",
                   np.clip(result.structural_result.edge_offset * 60.0,
                           0, 255))
    # Confidence / orientation visualizations for the demo page.
    util.save_gray(base / "confidence.png", result.field.confidence * 255.0)
    angle_vis = result.field.angle / np.pi * 255.0
    util.save_gray(base / "orientation.png", angle_vis)

    overlay = util.overlay_mask(result.restored, sample.mask, (255, 80, 60))
    util.save_rgb(base / "overlay.png", overlay)

    np.save(base / "restored.npy", result.restored)
    np.save(base / "edge_offset.npy",
            result.structural_result.edge_offset)
    np.save(base / "orientation.npy", result.field.angle)

    report = {
        "version": result.version,
        "component": sample.as_payload(),
        "orientation_field": structure.field_report(
            result.field, sample.mask),
        "sample_library": samples.library_report(
            result.patch_records, result.band),
        "sample_patches": [p.to_record() for p in result.patch_records],
        "synthesis": {
            "block_size": synthesis.BLOCK,
            "fill_order": [vars(record) for record in result.fill_history],
            "total_blocks": len(result.fill_history),
            "angle_tiers_deg": [float(np.rad2deg(t))
                                for t in synthesis.ANGLE_TIERS],
        },
        "blending": result.seam.metrics,
        "seams": result.seam.seams,
        "structural": structural.edge_offset_report(
            result.structural_result),
        "continuity": {
            "score": result.continuity.score,
            "lbp_chi": result.continuity.lbp_chi,
            "hog_chi": result.continuity.hog_chi,
            "excess_regions": result.continuity.excess_regions,
            "thresholds": metrics.thresholds(),
            "reference_histograms": result.continuity.reference_histograms,
            "fill_histograms": result.continuity.fill_histograms,
        },
        "accuracy": result.accuracy,
        "files": {
            "clean": "clean.png",
            "damaged": "damaged.png",
            "restored": "restored.png",
            "mask": "mask.png",
            "overlay": "overlay.png",
        },
    }
    util.write_json(base / "report.json", report)
    return report
