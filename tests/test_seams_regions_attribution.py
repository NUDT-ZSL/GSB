from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from tunnel_qc.attribution import attribute_region
from tunnel_qc.classification import (
    apply_seam_consistency,
    build_partition_components,
    merge_small_components,
)
from tunnel_qc.config import CLASS_IDS, CLASS_NAMES
from tunnel_qc.metrics import aggregate_heatmaps, compute_window_table
from tunnel_qc.seams import measure_all_seams
from tunnel_qc.validation import compose_reference, validate_dataset


def _majority(labels: np.ndarray, x0: int, x1: int, y0: int, y1: int) -> str:
    patch = labels[y0:y1, x0:x1]
    counts = np.bincount(patch.ravel(), minlength=len(CLASS_IDS))
    return CLASS_NAMES[int(np.argmax(counts))]


def test_known_seam_measurements_match_ground_truth(data_dir: Path, cfg):
    dataset, report = validate_dataset(data_dir, cfg)
    assert dataset is not None and report["status"] == "accepted"
    measured = measure_all_seams(dataset, cfg)
    by_id = {m["segment_id"]: m for m in measured}
    truth = json.loads((data_dir / "ground_truth.json").read_text(encoding="utf-8"))
    for expected in truth["seam_segments"]:
        mid = by_id[expected["segment_id"]]
        assert abs(mid["subpixel_displacement_px"]
                   - expected["expected_displacement_px"]) <= 0.75
        assert abs(mid["brightness_delta_luma"]
                   - expected["expected_brightness_delta_luma"]) <= 1.0
        if abs(expected["expected_displacement_px"]) == 2:
            assert mid["displacement_confidence"] >= 0.8
        if abs(expected["expected_brightness_delta_luma"]) == 16:
            assert mid["brightness_confidence"] >= 0.8


def test_known_regions_classify_and_attribute_correctly(data_dir: Path, cfg):
    dataset, report = validate_dataset(data_dir, cfg)
    assert dataset is not None and report["status"] == "accepted"
    reference = compose_reference(dataset)
    rows = compute_window_table(dataset.panorama, reference, cfg)
    heat = aggregate_heatmaps(rows, dataset.panorama.shape, cfg)
    measurements = measure_all_seams(dataset, cfg)
    labels, decisions = apply_seam_consistency(heat["labels"], dataset.seams, measurements, cfg)
    labels = merge_small_components(labels, cfg["classification"]["min_component_area"])
    components = build_partition_components(labels, dataset)

    truth = json.loads((data_dir / "ground_truth.json").read_text(encoding="utf-8"))
    for region in truth["defect_regions"]:
        observed = _majority(labels, region["x0"], region["x1"], region["y0"], region["y1"])
        assert observed == region["class"], (region["region_id"], observed, region["class"])
        attr = attribute_region(dataset, region, cfg)
        assert attr["primary_frame"] == region["primary_frame"], (region["region_id"], attr["ranking"][:3])

    assert set(c["class"] for c in components) == {"blur", "misalignment", "brightness"}
    # Each seam segment band must carry at most one non-clear class.
    for seam in dataset.seams:
        x = int(seam["x_column"])
        half = int(cfg["classification"]["seam_band_half_width"])
        band = labels[int(seam["y_start"]):int(seam["y_end"]), max(0, x - half):x + half]
        classes = [int(v) for v in np.unique(band) if int(v) != 0]
        assert len(classes) <= 1, (seam["segment_id"], classes)


def test_overlap_residual_breaks_misalignment_tie(data_dir: Path, cfg):
    dataset, _ = validate_dataset(data_dir, cfg)
    assert dataset is not None
    truth = json.loads((data_dir / "ground_truth.json").read_text(encoding="utf-8"))
    region = next(r for r in truth["defect_regions"] if r["region_id"] == "MIS-K1+240")
    attr = attribute_region(dataset, region, cfg)
    assert attr["primary_frame"] == "F07"
    assert attr["secondary_frame"] == "F08"
    assert attr["overlap_tie_break_used"] is True

