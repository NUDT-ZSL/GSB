"""Configuration loading with deterministic defaults."""

from __future__ import annotations

import json
import copy
from pathlib import Path


DEFAULT_CONFIG: dict = {
    "seed": 20261204,
    "image_canvas": 640,
    "contour_resample_points": 128,
    "edge_resample_points": 64,
    "shape_context": {
        "radial_bins": 5,
        "angular_bins": 12,
        "radial_min": 0.06,
        "radial_max": 2.2,
    },
    "min_contour_vertices": 6,
    "min_edge_points": 4,
    "min_edge_length_px": 24.0,
    "texture": {
        "resize_size": 128,
        "min_confidence": 0.40,
        "sobel_edge_threshold": 0.075,
    },
    "matching": {
        "top_k": 10,
        "silhouette_sc_threshold": 0.22,
        "edge_recall_dist": 0.24,
        "w_shape": 0.70,
        "w_texture": 0.30,
        "w_sc": 0.50,
        "w_edge_curv": 0.35,
        "w_full_curv": 0.15,
    },
    "fracture": {
        "max_normal_rmse_deg": 16.0,
        "min_curvature_corr": 0.70,
        "min_direction_continuity": 0.82,
        "max_curv_rmse_norm": 0.75,
        "max_shift_fraction": 0.18,
        "shift_steps": 13,
        "min_overlap": 0.70,
        "direction_tol_deg": 22.0,
    },
    "grouping": {
        "template_match_max_dist": 0.62,
        "assembled_match_max_dist": 0.15,
        "assembled_margin_min": 0.03,
        "template_margin_min": 0.08,
        "part_pair_margin": 0.10,
    },
    "acceptance": {
        "max_true_rank": 8,
        "min_true_validation_pass": 1.0,
        "min_hard_negative_reject": 1.0,
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: str | Path | None) -> dict:
    """Load config JSON and merge over defaults. ``path=None`` -> defaults."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path is not None:
        p = Path(path)
        with p.open("r", encoding="utf-8") as fh:
            user = json.load(fh)
        cfg = deep_merge(cfg, user)
    return cfg


def config_fingerprint(cfg: dict) -> str:
    import hashlib

    raw = json.dumps(cfg, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]
