from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from tunnel_qc.grading import grade_measurements
from tunnel_qc.pipeline import run_inspection
from tunnel_qc.seams import measure_all_seams
from tunnel_qc.validation import validate_dataset


def _hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def test_threshold_change_recomputes_grades_without_touching_raw_measurements(
        data_dir: Path, cfg):
    dataset, _ = validate_dataset(data_dir, cfg)
    assert dataset is not None
    raw = measure_all_seams(dataset, cfg)
    grades_a = grade_measurements(raw, cfg, dataset)
    cfg_b = copy.deepcopy(cfg)
    cfg_b["grading"]["displacement_watch_px"] = 3.0
    cfg_b["grading"]["displacement_rework_px"] = 4.0
    cfg_b["grading"]["brightness_watch_luma"] = 20.0
    cfg_b["grading"]["brightness_rework_luma"] = 24.0
    cfg_b["grading"]["blur_hf_watch"] = 0.30
    cfg_b["grading"]["blur_hf_rework"] = 0.20
    grades_b = grade_measurements(raw, cfg_b, dataset)

    raw_keys = ("displacement_px", "subpixel_displacement_px", "displacement_confidence",
                "brightness_delta_luma", "brightness_confidence", "hf_balance_ratio")
    for before, after in zip(raw, measure_all_seams(dataset, cfg)):
        for key in raw_keys:
            assert before[key] == after[key]

    a = {g["segment_id"]: g["grade"] for g in grades_a}
    b = {g["segment_id"]: g["grade"] for g in grades_b}
    assert a != b
    assert a["J1200-A"] == "rework"
    assert b["J1200-A"] in ("observe", "pass")


def test_repeat_runs_have_identical_heatmaps_tables_and_priority(
        data_dir: Path, thresholds_path: Path, tmp_path: Path):
    out_a = tmp_path / "run_a"
    out_b = tmp_path / "run_b"
    run_inspection(data_dir, out_a, thresholds_path, True)
    run_inspection(data_dir, out_b, thresholds_path, True)
    files_a = {p.name: _hash(p) for p in out_a.iterdir() if p.is_file()}
    files_b = {p.name: _hash(p) for p in out_b.iterdir() if p.is_file()}
    assert files_a == files_b
    for key in ("heatmap_multiscale.png", "heatmap_fine.png",
                "partition_mask.png", "rework_priority.csv",
                "seam_grades.csv", "seam_measurements.csv", "run_summary.json"):
        assert key in files_a

