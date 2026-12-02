from __future__ import annotations

import csv
import json
from pathlib import Path

from tunnel_qc.validation import validate_dataset


def _rewrite_csv(path: Path, mutate) -> None:
    with path.open("r", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    mutate(rows)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def test_valid_dataset_is_accepted(data_dir: Path, cfg):
    dataset, report = validate_dataset(data_dir, cfg)
    assert dataset is not None
    assert report["status"] == "accepted"
    assert report["checks"]["source_frames"] == 12
    assert report["checks"]["seam_segments"] == 22


def test_missing_source_frame_is_rejected(dataset_copy: Path, cfg):
    (dataset_copy / "blocks" / "frame_05.png").unlink()
    dataset, report = validate_dataset(dataset_copy, cfg)
    assert dataset is None
    assert report["status"] == "rejected"
    assert report["code"] == "E_MISSING_SOURCE_FRAME"
    assert report["statistics_run"] is False


def test_seam_out_of_bounds_is_rejected(dataset_copy: Path, cfg):
    seams = dataset_copy / "seams.csv"
    _rewrite_csv(seams, lambda rows: rows[0].update({"x_column": "9999"}))
    dataset, report = validate_dataset(dataset_copy, cfg)
    assert dataset is None
    assert report["code"] == "E_SEAM_OUT_OF_BOUNDS"


def test_mileage_pixel_mismatch_is_rejected(dataset_copy: Path, cfg):
    cal = dataset_copy / "mileage_calibration.csv"

    def mutate(rows):
        rows[5]["pixel_column"] = str(int(rows[5]["pixel_column"]) + 9)

    _rewrite_csv(cal, mutate)
    dataset, report = validate_dataset(dataset_copy, cfg)
    assert dataset is None
    assert report["code"] == "E_MILEAGE_PIXEL_MISMATCH"
    issue = report["issues"][0]
    assert issue["details"]["max_residual_px"] > cfg["validation"]["calibration_residual_px"]


def test_declared_bit_depth_mismatch_is_rejected(dataset_copy: Path, cfg):
    index_path = dataset_copy / "source_index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["panorama"]["bit_depth"] = 16
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    dataset, report = validate_dataset(dataset_copy, cfg)
    assert dataset is None
    assert report["code"] == "E_BITDEPTH_MISMATCH"


def test_geometry_mismatch_is_rejected(dataset_copy: Path, cfg):
    index_path = dataset_copy / "source_index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["panorama"]["width"] = int(index["panorama"]["width"]) + 1
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    dataset, report = validate_dataset(dataset_copy, cfg)
    assert dataset is None
    assert report["code"] == "E_GEOMETRY_MISMATCH"


def test_index_coverage_gap_is_rejected(dataset_copy: Path, cfg):
    index_path = dataset_copy / "source_index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    frames = index["frames"]
    frames[5]["x0"] = 1000
    frames[5]["coverage"] = [1000, 1200]
    frames[5]["stitch_left"] = 1000
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    dataset, report = validate_dataset(dataset_copy, cfg)
    assert dataset is None
    assert report["code"] == "E_INDEX_COVERAGE_GAP"

