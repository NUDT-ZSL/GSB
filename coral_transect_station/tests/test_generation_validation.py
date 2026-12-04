from __future__ import annotations

from coral_station.config import ProjectPaths
from coral_station.validation import validate_inputs
from coral_station.utils import load_json, load_rgb01


def test_all_raw_quadrats_have_declared_shape(project, cfg):
    paths = ProjectPaths(project)
    for index in range(cfg.quad_count):
        arr = load_rgb01(paths.raw_png(f"Q{index:02d}"))
        assert arr.shape == (cfg.quad_h, cfg.quad_w, 3)
        assert arr.min() >= 0.0 and arr.max() <= 1.0


def test_dirty_records_are_flagged_without_stopping_flow(project, cfg):
    paths = ProjectPaths(project)
    validation = validate_inputs(cfg, paths)
    issues = {q["quad_id"]: q["issues"] for q in validation["quadrats"] if q["issues"]}
    assert "Q05" in issues
    assert any("declared_bin" in note for note in issues["Q05"])
    q11 = next(q for q in validation["quadrats"] if q["quad_id"] == "Q11")
    assert q11["valid"] is False
    assert any("depth record missing" in note for note in q11["issues"])
    assert validation["valid_count"] == cfg.quad_count - 1


def test_bins_and_adjacency_bindings(project, cfg):
    paths = ProjectPaths(project)
    validation = validate_inputs(cfg, paths)
    quads = validation["quadrats"]
    assert quads[0]["prev_quad"] is None and quads[0]["next_quad"] == "Q01"
    assert quads[-1]["next_quad"] is None and quads[-1]["prev_quad"] == "Q10"
    bins = validation["bins"]
    assert set(bins) == {"0", "1", "2", "3"}
    assert "Q11" not in {q for members in bins.values() for q in members}


def test_overlap_annotations_match_config(project, cfg):
    paths = ProjectPaths(project)
    overlaps = load_json(paths.overlap_json)["overlaps"]
    assert len(overlaps) == cfg.quad_count - 1
    for item in overlaps:
        assert item["width"] == cfg.overlap
        assert item["height"] == cfg.quad_h
