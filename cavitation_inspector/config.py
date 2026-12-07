"""Default configuration for deterministic synthetic inspection runs."""

from copy import deepcopy


DEFAULT_CONFIG = {
    "seed": 20260308,
    "image_width": 320,
    "image_height": 256,
    "output_dir": "sample_output",
    "segmentation": {
        "background_median_size": 51,
        "contrast_thresholds": [7.0, 13.0],
        "closing_radius_px": 2,
        "min_area_px": 7,
        "min_peak_contrast": 15.0,
        "min_mean_contrast": 5.5,
        "nms_iou_threshold": 0.55,
        "nms_containment_threshold": 0.82,
        "oil_elongation_threshold": 1.9,
        "oil_opening_radius_px": 2,
        "coating_max_peak_contrast": 18.0,
        "coating_min_area_px": 1200,
        "coating_min_fill_ratio": 0.62,
    },
    "classification": {
        "cluster_area_px": 520.0,
        "cluster_area_soft_band_px": 90.0,
        "cluster_edge_fd": 0.95,
        "cluster_edge_fd_band": 0.020,
        "spall_shadow_gradient": 0.115,
        "spall_shadow_gradient_band": 0.022,
        "spall_edge_fd": 1.23,
        "spall_edge_fd_band": 0.055,
        "spall_edge_roughness": 1.48,
        "spall_edge_roughness_band": 0.10,
        "boundary_confidence_cap": 0.58,
        "low_confidence_threshold": 0.62,
    },
    "severity": {
        "component_minor_ratio": 0.007,
        "component_major_ratio": 0.020,
        "component_critical_ratio": 0.055,
        "cluster_count_boost_per_cluster": 0.004,
        "instance_minor_area_px": 70,
        "instance_major_area_px": 360,
        "instance_critical_area_px": 760,
        "instance_minor_ratio": 0.0010,
        "instance_major_ratio": 0.0045,
        "instance_critical_ratio": 0.0093,
    },
    "cross_view": {
        "max_surface_distance_mm": 2.8,
        "max_relative_area_difference": 0.40,
        "min_match_area_px": 20,
    },
    "reference_tolerance": {
        "area_relative": 0.12,
        "area_absolute_px": 5.0,
        "edge_fd_absolute": 0.10,
        "shadow_gradient_absolute": 0.075,
        "min_match_iou": 0.45,
    },
    "parts": [
        {
            "part_id": "runner",
            "part_name": "转轮",
            "part_seed": 101,
            "views": [
                {"view_id": "view_0", "camera_offset_mm": [0.0, 0.0]},
                {"view_id": "view_1", "camera_offset_mm": [11.0, -7.0]},
            ],
        },
        {
            "part_id": "guide_vane",
            "part_name": "导叶",
            "part_seed": 202,
            "views": [
                {"view_id": "view_0", "camera_offset_mm": [-3.0, 4.0]},
                {"view_id": "view_1", "camera_offset_mm": [8.0, -5.0]},
            ],
        },
        {
            "part_id": "stay_ring",
            "part_name": "固定导叶环",
            "part_seed": 303,
            "views": [
                {"view_id": "view_0", "camera_offset_mm": [0.0, 0.0]},
                {"view_id": "view_1", "camera_offset_mm": [13.0, 6.0]},
            ],
        },
    ],
    "camera": {
        "focal_px": [512.0, 512.0],
        "principal_point_px": [160.0, 128.0],
        "distance_mm": 100.0,
    },
}


def get_default_config():
    """Return a deep copy so callers cannot mutate process-wide defaults."""

    return deepcopy(DEFAULT_CONFIG)


def merged_config(overrides=None):
    """Merge a nested mapping into defaults without requiring every key."""

    config = get_default_config()
    if not overrides:
        return config
    _deep_update(config, overrides)
    return config


def _deep_update(target, source):
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = deepcopy(value)
