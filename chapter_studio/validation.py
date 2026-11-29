from __future__ import annotations

from typing import Any

import numpy as np

from .analysis import (
    HALO_ALLOWED_RADIUS_PX,
    ORDER_COLOR_TOLERANCE,
    ORDER_LUMINANCE_TOLERANCE,
    SPILL_ALPHA_THRESHOLD,
    TEXT_CONTRAST_THRESHOLD,
)
from .compositor import CompositeResult
from .generator import generate_chapter
from .model import BLEND_MODES, ChapterProject
from .utils import contrast_ratio


def verify_determinism(
    project: ChapterProject,
) -> dict[str, Any]:
    regenerated = generate_chapter(
        seed=project.seed,
        chapter=project.chapter,
        width=project.width,
        height=project.height,
    )
    layers_exact = len(project.layers) == len(regenerated.layers)
    layer_differences = []
    if layers_exact:
        for original, repeated in zip(project.layers, regenerated.layers):
            same_pixels = np.array_equal(original.pixels, repeated.pixels)
            same_parameters = (
                original.layer_id == repeated.layer_id
                and original.blend_mode == repeated.blend_mode
                and original.opacity == repeated.opacity
            )
            layers_exact = layers_exact and same_pixels and same_parameters
            if not (same_pixels and same_parameters):
                layer_differences.append(original.layer_id)
    masks_exact = np.array_equal(
        project.foreground_mask, regenerated.foreground_mask
    ) and np.array_equal(project.foreground_outline, regenerated.foreground_outline)
    regions_exact = [
        region.public_dict() for region in project.text_regions
    ] == [region.public_dict() for region in regenerated.text_regions]
    return {
        "passed": bool(layers_exact and masks_exact and regions_exact),
        "layer_pixels_exact": bool(layers_exact),
        "truth_masks_exact": bool(masks_exact),
        "text_regions_exact": bool(regions_exact),
        "different_layer_ids": layer_differences,
        "seed": project.seed,
        "chapter": project.chapter,
    }


def _check(
    checks: list[dict[str, Any]], check_id: str, passed: bool, detail: Any
) -> None:
    checks.append({"id": check_id, "passed": bool(passed), "detail": detail})


def validate_pipeline(
    project: ChapterProject,
    result: CompositeResult,
    analyses: dict[str, Any],
    determinism: dict[str, Any],
    local_recompute: dict[str, Any] | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    layer_modes_valid = all(
        layer.blend_mode in BLEND_MODES and 0.0 <= layer.opacity <= 1.0
        for layer in project.layers
    )
    _check(
        checks,
        "layer_parameters",
        layer_modes_valid,
        {
            "layer_count": len(project.layers),
            "allowed_blend_modes": list(BLEND_MODES),
        },
    )

    ledger_ok = result.contributions is not None and result.weighted_source is not None
    ledger_error = None
    alpha_error = None
    if ledger_ok:
        reconstructed = result.contributions.sum(axis=0, dtype=np.float64)
        ledger_error = float(
            np.abs(reconstructed - result.premultiplied).max()
        )
        alpha_error = float(
            np.abs(
                result.contributions[:, :, :, 3].sum(axis=0)
                - result.premultiplied[:, :, 3]
            ).max()
        )
        ledger_ok = ledger_error <= 1.0e-5 and alpha_error <= 1.0e-5
    _check(
        checks,
        "contribution_ledger_sum",
        ledger_ok,
        {
            "max_rgba_error": ledger_error,
            "max_alpha_error": alpha_error,
            "tolerance": 1.0e-5,
            "starting_state": [0.0, 0.0, 0.0, 0.0],
        },
    )

    truth_ok = bool(
        project.foreground_mask.any()
        and project.foreground_outline.any()
        and np.all(project.foreground_outline <= project.foreground_mask)
    )
    _check(
        checks,
        "foreground_truth",
        truth_ok,
        {
            "foreground_pixels": int(project.foreground_mask.sum()),
            "outline_pixels": int(project.foreground_outline.sum()),
        },
    )

    halo = analyses["halo"]["report"]
    halo_arrays = analyses["halo"]["arrays"]
    halo_mask = halo_arrays["mask"]
    halo_levels_valid = bool(
        halo_mask.sum() == halo.get("violation_pixel_count", -1)
        and (
            not halo_mask.any()
            or (
                np.all(halo_arrays["distance"][halo_mask] > HALO_ALLOWED_RADIUS_PX)
                and np.all(halo_arrays["severity"][halo_mask] >= 1)
                and np.all(halo_arrays["severity"][halo_mask] <= 3)
            )
        )
    )
    _check(
        checks,
        "halo_overflow",
        halo_levels_valid,
        {
            "violation_pixel_count": int(halo_mask.sum()),
            "allowed_radius_px": HALO_ALLOWED_RADIUS_PX,
            "by_level": halo.get("by_level", {}),
            "band_count": halo.get("band_count", 0),
            "level_lists": {
                key: value.get("band_count", 0)
                for key, value in halo.get("levels", {}).items()
            },
        },
    )

    spill = analyses["spill"]["report"]
    spill_arrays = analyses["spill"]["arrays"]
    spill_bands_valid = True
    for band in spill.get("bands", []):
        band_mask = spill_arrays["band_id"] == band["band_id"]
        if not np.any(band_mask):
            spill_bands_valid = False
            break
        observed = float(spill_arrays["rgb_delta"][band_mask].max())
        if abs(observed - band["max_channel_delta"]) > 1.0e-5:
            spill_bands_valid = False
            break
        owner = band["owner"]["layer_index"]
        if owner is not None and not 0 <= owner < len(project.layers):
            spill_bands_valid = False
            break
    alpha_consistent = (
        float(spill_arrays["alpha_delta"].max()) <= SPILL_ALPHA_THRESHOLD
    )
    _check(
        checks,
        "edge_spill_bands",
        spill_bands_valid
        and alpha_consistent == bool(spill.get("alpha_consistent"))
        and spill.get("spill_pixel_count")
        == int(spill_arrays["mask"].sum()),
        {
            "spill_pixel_count": int(spill_arrays["mask"].sum()),
            "band_count": spill.get("band_count", 0),
            "alpha_consistent": alpha_consistent,
            "bands_have_owner": all(
                band["owner"]["layer_id"] is not None
                for band in spill.get("bands", [])
            ),
        },
    )

    text = analyses["text"]["report"]
    text_regions_valid = True
    for region in text.get("regions", []):
        expected_ratio = contrast_ratio(
            region["text_luminance"], region["background_luminance"]
        )
        readable = region["contrast_ratio"] >= TEXT_CONTRAST_THRESHOLD
        if (
            abs(expected_ratio - region["contrast_ratio"]) > 1.0e-3
            or readable != region["readable"]
        ):
            text_regions_valid = False
            break
        if not readable and region["attribution"]["category"] not in {
            "background_too_bright",
            "glow_overlay",
            "layer_opacity_mismatch",
        }:
            text_regions_valid = False
            break
        share_sum = sum(
            item["contribution_share"] for item in region["related_layers"]
        )
        if share_sum > 1.0001:
            text_regions_valid = False
            break
    _check(
        checks,
        "text_contrast_and_attribution",
        text_regions_valid,
        {
            "threshold": TEXT_CONTRAST_THRESHOLD,
            "region_count": text.get("region_count", 0),
            "unreadable_region_count": text.get("unreadable_region_count", 0),
            "attributions": {
                region["region_id"]: region["attribution"]["category"]
                for region in text.get("regions", [])
            },
        },
    )

    order = analyses["order"]["report"]
    order_arrays = analyses["order"]["arrays"]
    order_regions_valid = bool(
        order.get("sensitive_pixel_count", 0)
        == int(order_arrays["mask"].sum())
    )
    if order_regions_valid:
        for region in order.get("regions", []):
            region_mask = order_arrays["band_id"] == region["region_id"]
            if not np.any(region_mask):
                order_regions_valid = False
                break
            if int(region_mask.sum()) != region["pixel_count"]:
                order_regions_valid = False
                break
            has_above_tolerance_pixel = np.any(
                (order_arrays["color_delta"][region_mask] > ORDER_COLOR_TOLERANCE)
                | (
                    np.abs(order_arrays["luminance_delta"][region_mask])
                    > ORDER_LUMINANCE_TOLERANCE
                )
            )
            if not has_above_tolerance_pixel:
                order_regions_valid = False
                break
            if region["direction"] not in {
                "screen_first_brighter",
                "screen_first_darker",
                "screen_first_more_chromatic",
                "screen_first_less_chromatic",
                "mixed",
            }:
                order_regions_valid = False
                break
    _check(
        checks,
        "order_sensitivity_regions",
        order_regions_valid,
        {
            "sensitive_pixel_count": order.get("sensitive_pixel_count", 0),
            "region_count": order.get("region_count", 0),
            "color_tolerance": ORDER_COLOR_TOLERANCE,
            "luminance_tolerance": ORDER_LUMINANCE_TOLERANCE,
            "directions": {
                region["region_id"]: region["direction"]
                for region in order.get("regions", [])
            },
        },
    )

    _check(
        checks,
        "deterministic_regeneration",
        bool(determinism.get("passed")),
        determinism,
    )

    if local_recompute is not None:
        _check(
            checks,
            "local_recompute_matches_full",
            bool(local_recompute.get("consistent"))
            and local_recompute.get("first_divergence") is None,
            {
                "consistent": local_recompute.get("consistent"),
                "first_divergence": local_recompute.get("first_divergence"),
                "max_channel_delta": local_recompute.get("max_channel_delta"),
                "affected_pixel_count": local_recompute.get(
                    "affected_pixel_count"
                ),
                "recomputed_roi": local_recompute.get("recomputed_roi"),
            },
        )

    passed = all(check["passed"] for check in checks)
    return {
        "passed": passed,
        "check_count": len(checks),
        "failed_check_count": sum(not check["passed"] for check in checks),
        "checks": checks,
    }

