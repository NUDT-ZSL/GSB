"""处理台关键验收指标的自动化测试。"""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jw.detection import injection_coverage
from jw.flatfield import estimate_and_correct, estimate_shared_center, gain_field_error
from jw.fusion import analyze_and_fuse
from jw.generator import GeneratorConfig, generate
from jw.metrics import fixed_region_mask, illumination_nonuniformity


def _build():
    cfg = GeneratorConfig()
    sample = generate(cfg)
    center = estimate_shared_center(sample["images"].astype(np.float64))
    corrected = []
    gains = []
    for k in range(cfg.n_focus):
        result = estimate_and_correct(
            sample["images"][k].astype(np.float64), sample["true_peak"], fixed_center=center
        )
        corrected.append(result.corrected)
        gains.append(result.gain_estimate)
    return sample, np.stack(corrected), np.stack(gains)


def test_deterministic_replay():
    cfg = GeneratorConfig()
    first = generate(cfg)
    second = generate(cfg)
    assert np.array_equal(first["images"], second["images"])
    assert np.array_equal(first["gains"], second["gains"])
    assert np.array_equal(first["reference"], second["reference"])
    assert np.array_equal(first["defocus_masks"], second["defocus_masks"])


def test_integer_pixel_range():
    sample = generate(GeneratorConfig())
    assert sample["images"].dtype == np.uint8
    assert sample["images"].min() >= 0 and sample["images"].max() <= 255


def test_flatfield_improves_nonuniformity():
    sample, corrected, _ = _build()
    region = fixed_region_mask(sample["images"].shape[1:])
    drops = []
    for k in range(sample["config"].n_focus):
        before = illumination_nonuniformity(sample["images"][k], region)
        after = illumination_nonuniformity(corrected[k], region)
        drops.append((before["std"] - after["std"]) / before["std"] * 100.0)
    assert all(drop >= 15.0 for drop in drops)


def test_gain_estimate_matches_truth():
    sample, _, gains = _build()
    for k in range(sample["config"].n_focus):
        error = gain_field_error(gains[k], sample["gains"][k])
        assert error["rmse"] < 0.06


def test_gain_cap_respects_peak_limit():
    sample, _, gains = _build()
    max_attenuation = 1.2 * sample["true_peak"]
    for k in range(sample["config"].n_focus):
        assert (1.0 - gains[k]).max() <= max_attenuation + 1e-9


def test_defocus_detection_overlaps_truth():
    sample, corrected, _ = _build()
    focus = analyze_and_fuse(corrected)
    truth = sample["any_defocus"].astype(bool)
    detected = focus.defocus_mask
    iou = np.count_nonzero(truth & detected) / max(np.count_nonzero(truth | detected), 1)
    assert iou >= 0.4


def test_fusion_sharpness_retention():
    sample, corrected, _ = _build()
    from jw.metrics import edge_sharpness

    focus = analyze_and_fuse(corrected)
    reference = edge_sharpness(sample["reference"].astype(np.float64), sample["facet_edge"])
    fused = edge_sharpness(focus.fused, sample["facet_edge"])
    retention = fused["mean_gradient"] / reference["mean_gradient"]
    assert retention >= 0.85


def test_injection_coverage():
    sample, corrected, gains = _build()
    from jw.detection import residual_vignette_pixels

    residual, _ = residual_vignette_pixels(
        corrected, gains, structure_mask=sample["gap_mask"]
    )
    coverage = injection_coverage(residual, sample["residual_patch"])
    assert coverage["coverage_ratio"] >= 0.9
