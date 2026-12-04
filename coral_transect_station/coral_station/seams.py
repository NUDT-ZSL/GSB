"""拼接缝两侧条带色差与珊瑚结构边缘位移测量，输出超阈值接缝清单。"""

from __future__ import annotations

import numpy as np

from .config import Config, ProjectPaths
from .utils import dump_json, horizontal_strip_shift, pair_id, write_csv

SEAM_FIELDS = [
    "pair_id", "left_quad", "right_quad", "left_bin", "right_bin",
    "overlap_global_x0", "overlap_global_x1", "seam_global_x",
    "color_diff_r", "color_diff_g", "color_diff_b", "color_diff_max",
    "shift_px_signed", "shift_px_abs", "correlation",
    "color_grade", "shift_grade", "over_threshold",
]


def _color_grade(value: float, cfg: Config) -> str:
    if value >= cfg.color_fail:
        return "fail"
    if value >= cfg.color_watch:
        return "watch"
    return "pass"


def _shift_grade(value: float, cfg: Config) -> str:
    if value >= cfg.shift_fail:
        return "fail"
    if value >= cfg.shift_watch:
        return "watch"
    return "pass"


def analyze_seams(cfg: Config, paths: ProjectPaths, validation: dict,
                  parameters: dict, overlaps: list[dict] | None = None) -> list[dict]:
    if overlaps is None:
        from .utils import load_json
        overlaps = load_json(paths.overlap_json)["overlaps"]

    valid_ids = {item["quad_id"] for item in validation["quadrats"] if item["valid"]}
    rows: list[dict] = []
    for item in overlaps:
        left, right = item["pair"]
        if left not in valid_ids or right not in valid_ids:
            continue
        left_img = np.load(paths.quad_cache_npy(left))
        right_img = np.load(paths.quad_cache_npy(right))
        # 同一片物理重叠区：左样方局部坐标 [stride, quad_w)，右样方局部坐标 [0, overlap)
        left_cols = slice(cfg.stride, cfg.stride + cfg.overlap)
        right_cols = slice(0, cfg.overlap)
        left_strip = left_img[:, left_cols, :]
        right_strip = right_img[:, right_cols, :]
        # 色差换算到声明位深的码值量纲，与 color_watch / color_fail 阈值同量纲
        color_diff = np.abs(
            left_strip.mean(axis=(0, 1)) - right_strip.mean(axis=(0, 1))
        ) * cfg.max_value

        shift_signed, correlation = horizontal_strip_shift(
            left_strip, right_strip, cfg.edge_shift_max_lag)
        shift_abs = abs(shift_signed)
        color_grade = _color_grade(float(color_diff.max()), cfg)
        shift_grade = _shift_grade(shift_abs, cfg)

        gx0 = item["left_global_x0"]
        row = {
            "pair_id": pair_id(left, right),
            "left_quad": left,
            "right_quad": right,
            "left_bin": parameters[left]["depth_bin"],
            "right_bin": parameters[right]["depth_bin"],
            "overlap_global_x0": gx0,
            "overlap_global_x1": gx0 + item["width"] - 1,
            "seam_global_x": gx0 + item["width"] // 2,
            "color_diff_r": float(color_diff[0]),
            "color_diff_g": float(color_diff[1]),
            "color_diff_b": float(color_diff[2]),
            "color_diff_max": float(color_diff.max()),
            "shift_px_signed": shift_signed,
            "shift_px_abs": shift_abs,
            "correlation": correlation,
            "color_grade": color_grade,
            "shift_grade": shift_grade,
            "over_threshold": color_grade != "pass" or shift_grade != "pass",
        }
        rows.append(row)
        dump_json(paths.seam_cache_json(row["pair_id"]), row)

    rows.sort(key=lambda row: row["seam_global_x"])
    write_csv(paths.seam_csv, rows, SEAM_FIELDS)
    dump_json(paths.seam_json, rows)
    return rows
