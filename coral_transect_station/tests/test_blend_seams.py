from __future__ import annotations

import numpy as np

from coral_station.blend import build_weights
from coral_station.config import ProjectPaths
from coral_station.utils import load_json
from coral_station.validation import validate_inputs


def test_weights_normalize_in_overlap_and_stay_unit_outside(project, cfg):
    paths = ProjectPaths(project)
    validation = validate_inputs(cfg, paths)
    weights = build_weights(cfg, validation)
    total = sum(weights.values())
    covered = total > 0
    assert np.max(np.abs(total[covered] - 1.0)) < 1e-12
    # 非重叠列应只有单一样方权重为 1
    single_columns = [col for col in range(0, cfg.quad_w - cfg.overlap)]
    assert np.allclose(total[:, single_columns][covered[:, single_columns]], 1.0)


def test_mosaic_single_source_pixels_keep_quadrat_value(project, cfg):
    paths = ProjectPaths(project)
    mosaic = np.load(paths.cache_dir / "mosaic_float.npy")
    first = np.load(paths.quad_cache_npy("Q00"))
    # Q00 起始的非重叠区域不与任何邻片融合，必须逐像素等于原样方
    assert np.array_equal(mosaic[:, : cfg.quad_w - cfg.overlap],
                          first[:, : cfg.quad_w - cfg.overlap])


def test_depth_jump_and_edge_shift_seams_are_pointed_out(project, cfg):
    paths = ProjectPaths(project)
    seams = {row["pair_id"]: row for row in load_json(paths.seam_json)}
    depth_jump = seams["Q06_Q07"]
    edge_shift = seams["Q09_Q10"]
    assert depth_jump["color_grade"] in {"watch", "fail"}
    assert depth_jump["overlap_global_x0"] == 7 * cfg.stride
    assert edge_shift["shift_px_abs"] >= 3.0
    assert edge_shift["shift_grade"] != "pass"
    assert edge_shift["overlap_global_x0"] == 10 * cfg.stride


def test_seam_list_fields_are_complete(project):
    paths = ProjectPaths(project)
    seams = load_json(paths.seam_json)
    required = {"pair_id", "left_quad", "right_quad", "overlap_global_x0",
                "overlap_global_x1", "color_diff_r", "color_diff_g",
                "color_diff_b", "shift_px_abs", "color_grade", "shift_grade"}
    for row in seams:
        assert required.issubset(row)
