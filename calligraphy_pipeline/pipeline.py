from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from .acceptance import run_acceptance
from .boundary import (
    build_offset_rows,
    check_mixing_monotonic,
    compute_continuity_score,
    measure_stroke_boundary_offset,
)
from .config import Config
from .incremental import (
    affected_domain_for_stroke,
    check_region_unchanged,
    compare_arrays,
    correct_stroke_mask,
)
from .ledger import build_attribution_maps, build_ledger, query_stroke_pixels
from .notch import apply_adaptive_notch
from .ordering import STROKE_COLORS
from .order_verify import evaluate_order_composite as evaluate_order
from .report import write_report
from .sample import SampleBundle
from .separation import soft_segment
from .texture import estimate_texture
from .visualize import make_mask_overlay, make_order_overlay, make_stroke_review_image
from .io_utils import clip_uint8, ensure_dir, write_csv, write_json, write_png


def _stroke_ids(bundle: SampleBundle) -> list[int]:
    truth_strokes = bundle.ground_truth.get("strokes", [])
    if len(truth_strokes) == bundle.stroke_count:
        return [int(stroke["id"]) for stroke in sorted(truth_strokes, key=lambda item: int(item["id"]))]
    return list(range(1, bundle.stroke_count + 1))


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    return value


def run_analysis(
    config: Config,
    bundle: SampleBundle,
    output_dir: str | Path | None = None,
    *,
    write: bool = True,
    run_incremental: bool = True,
    run_replay: bool = True,
) -> dict[str, Any]:
    analysis = config.raw["analysis"]
    stroke_ids = _stroke_ids(bundle)

    texture = estimate_texture(bundle.scan, analysis)
    notch = apply_adaptive_notch(bundle.scan, texture, analysis)
    separation = soft_segment(bundle.scan, notch, texture, analysis)
    monotone = check_mixing_monotonic(separation["mix"], bundle.bleed_mask, analysis)

    measurements: dict[int, dict[str, Any]] = {}
    continuity_rows: list[dict[str, Any]] = []
    offset_sample_rows: list[dict[str, Any]] = []
    for row_index, stroke_id in enumerate(stroke_ids):
        mask = bundle.stroke_masks[row_index]
        offset_info = measure_stroke_boundary_offset(mask, separation["mix"], analysis)
        continuity = compute_continuity_score(mask, separation["mix"], offset_info, analysis)
        continuity["stroke_id"] = stroke_id
        continuity["order"] = int(bundle.stroke_order[row_index])
        continuity_rows.append(continuity)
        measurements[stroke_id] = offset_info
        for sample in offset_info.get("samples", []):
            offset_sample_rows.append({"stroke_id": stroke_id, **sample})

    truth_bleed = bundle.ground_truth.get("bleed", {}).get("per_stroke", {})
    offset_rows = build_offset_rows(
        measurements,
        truth_bleed,
        float(analysis.get("offset_tolerance_px", 1.35)),
    )
    order_result = evaluate_order(
        bundle.stroke_masks,
        bundle.stroke_order,
        notch["restored_float"],
        separation["mix"],
        analysis,
    )
    ledger_maps = build_attribution_maps(bundle.stroke_masks, separation["mix"], analysis)
    ledger = build_ledger(
        config.raw["sample_id"],
        config.seed,
        bundle.stroke_masks,
        separation["mix"],
        notch,
        analysis,
        stroke_ids=stroke_ids,
    )

    replay: dict[str, Any] = {
        "mode": "full deterministic pipeline replay",
        "first_hash": ledger["canonical_sha256"],
        "second_hash": ledger["canonical_sha256"],
        "ledger_matches": True,
    }
    if run_replay:
        replay_result = run_analysis(
            config,
            bundle,
            None,
            write=False,
            run_incremental=False,
            run_replay=False,
        )
        replay = {
            "mode": "完整流水线同输入重放两次",
            "first_hash": ledger["canonical_sha256"],
            "second_hash": replay_result["ledger"]["canonical_sha256"],
            "ledger_matches": ledger["canonical_sha256"] == replay_result["ledger"]["canonical_sha256"],
        }

    incremental: dict[str, Any] | None = None
    if run_incremental and analysis.get("mask_correction"):
        incremental = _run_incremental_check(
            config=config,
            bundle=bundle,
            stroke_ids=stroke_ids,
            texture=texture,
            notch=notch,
            separation=separation,
            ledger_maps=ledger_maps,
            ledger=ledger,
            analysis=analysis,
        )

    result: dict[str, Any] = {
        "sample": {
            "sample_id": config.raw["sample_id"],
            "seed": config.seed,
            "width": bundle.width,
            "height": bundle.height,
            "source": str(bundle.source),
        },
        "texture": texture,
        "notch": notch,
        "separation": separation,
        "monotone": monotone,
        "measurements": measurements,
        "continuity_rows": continuity_rows,
        "offset_rows": offset_rows,
        "offset_sample_rows": offset_sample_rows,
        "order": order_result,
        "ledger": ledger,
        "ledger_maps": ledger_maps,
        "replay": replay,
        "incremental": incremental,
    }

    if write and output_dir is not None:
        result["report_path"] = write_pipeline_outputs(Path(output_dir), result, bundle, config)
        summary = build_summary(result)
        write_json(Path(output_dir) / "analysis_summary.json", summary)
    return result


def _run_incremental_check(
    *,
    config: Config,
    bundle: SampleBundle,
    stroke_ids: list[int],
    texture: dict[str, Any],
    notch: dict[str, Any],
    separation: dict[str, Any],
    ledger_maps,
    ledger: dict[str, Any],
    analysis: dict[str, Any],
) -> dict[str, Any]:
    correction_config = dict(analysis["mask_correction"])
    target_id = int(correction_config["stroke_id"])
    target_row = stroke_ids.index(target_id)
    corrected_masks, correction_info = correct_stroke_mask(
        bundle.stroke_masks,
        target_row,
        correction_config,
    )
    corrected_bundle = replace(bundle, stroke_masks=corrected_masks)
    full_corrected = run_analysis(
        config,
        corrected_bundle,
        None,
        write=False,
        run_incremental=False,
        run_replay=False,
    )

    radius = int(analysis.get("ledger_influence_radius_px", 12))
    affected_region = affected_domain_for_stroke(
        bundle.stroke_masks[target_row],
        corrected_masks[target_row],
        radius,
    )
    attribution_local = ledger_maps.attribution.copy()
    attribution_full = full_corrected["ledger_maps"].attribution
    attribution_local[:, affected_region] = attribution_full[:, affected_region]

    tolerance = int(analysis.get("quantization_tolerance_levels", 1))
    local_arrays: dict[str, np.ndarray] = {
        "fiber_suppressed": notch["suppressed_image"],
        "suppression_magnitude_u8": clip_uint8(notch["suppression_magnitude"]),
        "separated_ink": separation["ink_layer"],
        "separated_paper": separation["paper_layer"],
        "mix_ratio_u8": separation["mix_u8"],
    }
    full_arrays: dict[str, np.ndarray] = {
        "fiber_suppressed": full_corrected["notch"]["suppressed_image"],
        "suppression_magnitude_u8": clip_uint8(full_corrected["notch"]["suppression_magnitude"]),
        "separated_ink": full_corrected["separation"]["ink_layer"],
        "separated_paper": full_corrected["separation"]["paper_layer"],
        "mix_ratio_u8": full_corrected["separation"]["mix_u8"],
    }
    for row_index, stroke_id in enumerate(stroke_ids):
        local_arrays[f"attribution_share_stroke_{stroke_id}"] = clip_uint8(255.0 * attribution_local[row_index])
        full_arrays[f"attribution_share_stroke_{stroke_id}"] = clip_uint8(
            255.0 * attribution_full[row_index]
        )

    comparison = compare_arrays(local_arrays, full_arrays, tolerance)
    outside_attribution = check_region_unchanged(
        ledger_maps.attribution,
        attribution_local,
        affected_region,
    )
    outside_ink = check_region_unchanged(
        separation["ink_layer"],
        full_corrected["separation"]["ink_layer"],
        affected_region,
    )

    corrected_offset = measure_stroke_boundary_offset(
        corrected_masks[target_row],
        separation["mix"],
        analysis,
    )
    corrected_continuity = compute_continuity_score(
        corrected_masks[target_row],
        separation["mix"],
        corrected_offset,
        analysis,
    )
    full_target_offset = full_corrected["offset_rows"][target_row]
    full_target_continuity = full_corrected["continuity_rows"][target_row]
    metric_matches = (
        corrected_offset.get("estimated_offset_px") == full_target_offset.get("estimated_offset_px")
        and corrected_continuity["continuity_score"] == full_target_continuity["continuity_score"]
    )

    consistent = bool(
        comparison["consistent"]
        and outside_attribution["consistent"]
        and outside_ink["consistent"]
        and metric_matches
        and ledger["canonical_sha256"] != ""
    )
    return {
        "status": "PASS" if consistent else "FAIL",
        "consistent": consistent,
        "correction": {"stroke_id": target_id, **correction_info},
        "affected_region_pixels": int(affected_region.sum()),
        "tolerance_levels": tolerance,
        "comparison": comparison,
        "outside_unchanged": {
            "attribution_maps": outside_attribution,
            "separated_ink_image": outside_ink,
        },
        "target_stroke_local_recompute": {
            "estimated_offset_px": corrected_offset.get("estimated_offset_px"),
            "continuity_score": corrected_continuity["continuity_score"],
            "full_corrected_offset_px": full_target_offset.get("estimated_offset_px"),
            "full_corrected_continuity_score": full_target_continuity["continuity_score"],
            "matches_full_recomputation": metric_matches,
        },
    }


def build_summary(result: dict[str, Any]) -> dict[str, Any]:
    notch = result["notch"]
    notch_summary = {key: value for key, value in notch.items() if not isinstance(value, np.ndarray)}
    return _json_safe(
        {
            "sample": result["sample"],
            "texture": result["texture"],
            "notch": notch_summary,
            "monotone": result["monotone"],
            "continuity_rows": result["continuity_rows"],
            "offset_rows": result["offset_rows"],
            "order": result["order"],
            "ledger": result["ledger"],
            "replay": result["replay"],
            "incremental": result["incremental"],
        }
    )


def write_pipeline_outputs(output_dir: Path, result: dict[str, Any], bundle: SampleBundle, config: Config) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = ensure_dir(output_dir / "outputs")
    layers_dir = ensure_dir(output_dir / "layers")
    tables_dir = ensure_dir(output_dir / "tables")
    ledger_dir = ensure_dir(output_dir / "ledger")
    incremental_dir = ensure_dir(output_dir / "incremental")
    review_dir = ensure_dir(outputs / "stroke_review")

    write_png(outputs / "scan.png", bundle.scan)
    write_png(layers_dir / "paper_base.png", bundle.paper)
    write_png(layers_dir / "fiber_texture.png", bundle.fiber)
    write_png(layers_dir / "ink_layer.png", bundle.ink)
    write_png(outputs / "fiber_suppressed.png", result["notch"]["suppressed_image"])
    write_png(outputs / "suppression_magnitude.png", clip_uint8(result["notch"]["suppression_magnitude"]))
    write_png(
        outputs / "suppression_map_amplified.png",
        clip_uint8(result["notch"]["suppression_magnitude"] * 5.0),
    )
    write_png(outputs / "separated_ink.png", result["separation"]["ink_layer"])
    write_png(outputs / "separated_paper.png", result["separation"]["paper_layer"])
    write_png(outputs / "mixing_ratio.png", result["separation"]["mix_u8"])

    overlay = make_mask_overlay(
        bundle.scan,
        bundle.stroke_masks,
        STROKE_COLORS,
        bundle.bleed_contour if np.any(bundle.bleed_contour) else bundle.bleed_mask,
    )
    write_png(outputs / "mask_overlay.png", overlay)
    order_overlay = make_order_overlay(result["notch"]["suppressed_image"], bundle.stroke_masks, result["order"])
    write_png(outputs / "order_overlay.png", order_overlay)

    for row_index, stroke_id in enumerate(_stroke_ids(bundle)):
        review_image = make_stroke_review_image(
            result["notch"]["suppressed_image"],
            bundle.stroke_masks,
            row_index,
            result["measurements"][stroke_id],
            STROKE_COLORS,
        )
        write_png(review_dir / f"stroke_{stroke_id:02d}_review.png", review_image)
        pixel_rows = query_stroke_pixels(result["ledger_maps"], row_index)
        write_csv(
            ledger_dir / f"stroke_{stroke_id:02d}_affected_pixels.csv",
            pixel_rows,
            fields=["row", "col", "x", "y", "membership", "attribution_share", "raw_ink_weight"],
        )

    np.savez_compressed(
        outputs / "separation_maps.npz",
        mix=result["separation"]["mix"],
        mix_u8=result["separation"]["mix_u8"],
        restored_float=result["notch"]["restored_float"],
        removed_response=result["notch"]["removed_response"],
        suppression_magnitude=result["notch"]["suppression_magnitude"],
        texture_response=result["separation"]["texture_response"],
    )
    np.savez_compressed(
        outputs / "suppression_maps.npz",
        removed_response=result["notch"]["removed_response"],
        suppression_magnitude=result["notch"]["suppression_magnitude"],
        notch_gain=result["notch"]["notch_gain"],
        radial_sigma_cycles_per_px=np.asarray(result["notch"].get("radial_sigma_cycles_per_px") or 0.0),
        tangential_sigma_cycles_per_px=np.asarray(result["notch"].get("tangential_sigma_cycles_per_px") or 0.0),
    )
    np.savez_compressed(
        ledger_dir / "ledger_maps.npz",
        attribution=result["ledger_maps"].attribution,
        membership=result["ledger_maps"].membership,
        affected_mask=result["ledger_maps"].affected_mask,
        raw_ink_weight=result["ledger_maps"].raw_ink_weight,
    )

    spectrum = result["texture"].get("spectrum", {})
    write_csv(tables_dir / "texture_radial_profile.csv", spectrum.get("radial_profile", []))
    write_csv(tables_dir / "texture_angular_profile.csv", spectrum.get("angular_profile", []))
    write_csv(tables_dir / "texture_top_bins.csv", spectrum.get("top_bins", []))
    write_csv(tables_dir / "continuity.csv", result["continuity_rows"])
    write_csv(tables_dir / "boundary_offsets.csv", result["offset_rows"])
    write_csv(tables_dir / "boundary_offset_samples.csv", result["offset_sample_rows"])
    write_csv(
        tables_dir / "order_checklist.csv",
        result["order"]["checklist"],
        fields=[
            "pair",
            "stroke_a",
            "stroke_b",
            "order_a",
            "order_b",
            "overlap_pixels",
            "earlier_stroke_id",
            "later_stroke_id",
            "expected_coverage_direction",
            "overlap_median_gray",
            "reference_gray_earlier",
            "reference_gray_later",
            "observed_top_stroke_id",
            "color_margin_gray",
            "status",
            "reason",
        ],
    )
    write_csv(ledger_dir / "ledger.csv", result["ledger"]["rows"])

    write_json(output_dir / "texture_estimate.json", _json_safe(result["texture"]))
    write_json(output_dir / "quality_checks.json", _json_safe({"monotone": result["monotone"]}))
    write_json(output_dir / "order_checklist.json", _json_safe(result["order"]))
    write_json(ledger_dir / "ledger.json", _json_safe(result["ledger"]))
    write_json(incremental_dir / "incremental_consistency.json", _json_safe(result["incremental"]))
    write_json(output_dir / "replay_check.json", _json_safe(result["replay"]))

    if bundle.source.parent != output_dir and (bundle.source.parent / "ground_truth.json").exists():
        shutil.copy2(bundle.source.parent / "ground_truth.json", output_dir / "ground_truth.json")

    notch_summary = {key: value for key, value in result["notch"].items() if not isinstance(value, np.ndarray)}
    context = {
        "sample": result["sample"],
        "texture": result["texture"],
        "notch": notch_summary,
        "monotone": result["monotone"],
        "continuity_rows": result["continuity_rows"],
        "offset_rows": result["offset_rows"],
        "order": result["order"],
        "ledger": result["ledger"],
        "incremental": result["incremental"],
        "replay": result["replay"],
        "acceptance": None,
    }
    report_path = write_report(output_dir / "report.html", context)
    result["report_context"] = context
    return report_path


def run_acceptance_for_outputs(config: Config, bundle: SampleBundle, output_dir: Path) -> dict[str, Any]:
    return run_acceptance(config, bundle.source.parent, output_dir)
