from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .color import (
    hue_shift_degrees,
    lab_chroma,
    lab_hue_degrees,
    rgb_to_lab,
)
from .contrast import local_contrast_map
from .params import MappingParams
from .pipeline import PipelineResult


def expected_quantization_levels(
    fused_rgb: np.ndarray,
    damage_mask: np.ndarray,
    params: MappingParams,
) -> np.ndarray:
    levels = np.full(damage_mask.shape, -1, dtype=np.int16)
    damage = damage_mask > 0
    lab = rgb_to_lab(np.asarray(fused_rgb, dtype=np.uint8)[damage])
    stretched = np.clip(params.emphasis * (lab[:, 0] - 50.0) + 50.0, 0.0, 100.0)
    width = 100.0 / params.levels
    level = np.floor(stretched / width).astype(np.int64)
    level = np.clip(level, 0, params.levels - 1)
    levels[damage] = level
    return levels


def expected_outside_gamut(
    fused_rgb: np.ndarray,
    damage_mask: np.ndarray,
    params: MappingParams,
) -> np.ndarray:
    lab = rgb_to_lab(fused_rgb)
    lossless = damage_mask == 0
    lightness = lab[..., 0]
    chroma = lab_chroma(lab)
    outside = lossless & (
        (lightness < params.target_gamut.l_min)
        | (lightness > params.target_gamut.l_max)
        | (chroma > params.target_gamut.chroma_max)
    )
    return outside


def _manual_contrast_metric(
    enhanced_rgb: np.ndarray,
    quantized_rgb: np.ndarray,
    damage_mask: np.ndarray,
    window: int,
) -> tuple[np.ndarray, float]:
    before_l = rgb_to_lab(enhanced_rgb)[..., 0]
    after_l = rgb_to_lab(quantized_rgb)[..., 0]
    after = local_contrast_map(after_l, window)
    damage = damage_mask > 0
    metric = float(np.mean(after[damage]) / 100.0) if damage.any() else 0.0
    return after, metric


def write_verification_truth(
    output_dir: str | Path,
    result: PipelineResult,
) -> dict[str, Any]:
    directory = Path(output_dir) / "verification"
    truth_dir = directory / "truth"
    truth_dir.mkdir(parents=True, exist_ok=True)

    quant_truth = expected_quantization_levels(
        result.fusion.fused_rgb,
        result.fusion.region_class,
        result.params,
    )
    outside_truth = expected_outside_gamut(
        result.fusion.fused_rgb,
        result.fusion.region_class,
        result.params,
    )
    before_hue = lab_hue_degrees(rgb_to_lab(result.fusion.fused_rgb))
    after_hue = lab_hue_degrees(rgb_to_lab(result.gamut.mapped_rgb))
    hue_shift_truth = np.abs(hue_shift_degrees(before_hue, after_hue))
    violation_truth = outside_truth & (hue_shift_truth > result.params.hue_shift_limit_deg)

    contrast_after_truth, metric_truth = _manual_contrast_metric(
        result.quantization.enhanced_rgb,
        result.quantization.quantized_rgb,
        result.fusion.region_class,
        result.params.window,
    )

    np.save(truth_dir / "expected_quantization_levels.npy", quant_truth)
    np.save(truth_dir / "expected_outside_gamut.npy", outside_truth)
    np.save(truth_dir / "expected_hue_shift.npy", hue_shift_truth.astype(np.float64))
    np.save(truth_dir / "expected_hue_violation.npy", violation_truth)
    np.save(truth_dir / "expected_contrast_after.npy", contrast_after_truth.astype(np.float64))

    checks = {
        "region_truth_category_aligned": bool(
            "category_id" in result.layers.region_truth
            and np.array_equal(result.layers.region_truth["category_id"], result.layers.damage_mask)
        )
        if result.layers.region_truth
        else True,
        "quantization_levels_equal_truth": bool(
            np.array_equal(quant_truth, result.level_map)
        ),
        "outside_gamut_equal_truth": bool(
            np.array_equal(outside_truth, result.gamut.outside_gamut_mask)
        ),
        "hue_violations_equal_truth": bool(
            np.array_equal(violation_truth, result.gamut.exceeded_mask)
        ),
        "contrast_metric_equal_truth": bool(
            abs(metric_truth - result.contrast.identifiability_index) <= 1e-12
        ),
        "contrast_after_equal_truth": bool(
            np.allclose(
                contrast_after_truth,
                result.contrast.after_map,
                rtol=0.0,
                atol=1e-12,
            )
        ),
    }
    manifest = {
        "version": "independent-formula-truth-v1",
        "seed": int(result.seed),
        "height": int(result.layers.shape[0]),
        "width": int(result.layers.shape[1]),
        "parameters": result.params.to_dict(),
        "truth_files": [
            "truth/expected_quantization_levels.npy",
            "truth/expected_outside_gamut.npy",
            "truth/expected_hue_shift.npy",
            "truth/expected_hue_violation.npy",
            "truth/expected_contrast_after.npy",
        ],
        "formulas": {
            "quantization": "level = floor(clip(50 + emphasis * (L - 50), 0, 100) / (100 / levels)); clipped to [0, levels - 1]",
            "outside_gamut": "lossless and (L < l_min or L > l_max or chroma > chroma_max)",
            "hue_violation": "outside_gamut and abs(wrap(mapped_hue - original_hue)) > hue_shift_limit_deg",
            "contrast": "CIELAB L*; odd window max(L) - min(L); identifiability_index = mean(damage-window contrast) / 100",
        },
    }
    (truth_dir / "truth_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    verification = {
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "truth_directory": str(truth_dir),
        "truth_manifest": str(truth_dir / "truth_manifest.json"),
        "computed": {
            "quantization_truth_level_count": int(np.count_nonzero(quant_truth >= 0)),
            "outside_gamut_truth_count": int(np.count_nonzero(outside_truth)),
            "hue_violation_truth_count": int(np.count_nonzero(violation_truth)),
            "contrast_metric_truth": metric_truth,
        },
    }
    (directory / "verification.json").write_text(
        json.dumps(verification, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return verification
