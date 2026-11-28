from __future__ import annotations

from copy import deepcopy


SOURCE_LABELS = {
    "symmetry_mapping": "对称映射",
    "texture_reference": "纹样参考",
    "manual_adjust": "手工微调",
}

SOURCE_COLORS = {
    "symmetry_mapping": [0.82, 0.48, 0.28],
    "texture_reference": [0.46, 0.58, 0.36],
    "manual_adjust": [0.38, 0.52, 0.72],
    "original": [0.62, 0.37, 0.24],
}


DEFAULT_CONFIG = {
    "seed": 20261129,
    "sample": {
        "n_theta": 96,
        "n_z": 56,
        "z_min": 0.06,
        "z_max": 1.04,
        "displacement_resolutions": [64, 128, 256, 512],
        "render_size": 512,
    },
    "symmetry": {
        "axis": [0.0, 0.0, 1.0],
        "axis_point": [0.0, 0.0, 0.0],
        "mirror_plane_normal": [1.0, 0.0, 0.0],
        "mirror_angle_deg": 0.0,
    },
    "stitching": {
        "normal_constraint_strength": 0.90,
        "normal_threshold_deg": 8.0,
        "transitions_per_patch": 4,
        "transition_width_base": 0.065,
        "boundary_blend": 0.78,
    },
    "displacement": {
        "baseline": {
            "source_kind": "texture_reference",
            "map_resolution": 512,
            "scale": 0.0022,
            "uv_offset": [0.37, 0.08],
            "uv_scale": [1.0, 1.0],
            "mirror_u": False,
            "note": "原始区域统一采样的陶土颗粒基准层",
        }
    },
    "diagnostics": {
        "normal_threshold_deg": 18.0,
        "displacement_threshold": 0.0022,
        "report_angle_tolerance_deg": 1.0e-7,
        "band_samples": 3,
    },
    "incremental": {
        "displacement_tolerance": 1.0e-9,
        "normal_tolerance": 1.0e-9,
        "normal_angle_tolerance_deg": 1.0e-6,
    },
    "regions": {
        "rim_notch": {
            "patch_candidate": "cand_rim_notch_symmetry_mirror",
            "displacement_sources": [
                {
                    "operation_id": "rim-op-01",
                    "source_kind": "symmetry_mapping",
                    "map_resolution": 256,
                    "scale": 0.0048,
                    "alpha": 1.0,
                    "uv_offset": [0.0, 0.0],
                    "uv_scale": [1.0, 1.0],
                    "mirror_u": True,
                    "note": "以对称侧口沿纹样建立基础位移",
                },
                {
                    "operation_id": "rim-op-02",
                    "source_kind": "texture_reference",
                    "map_resolution": 512,
                    "scale": 0.0027,
                    "alpha": 0.42,
                    "uv_offset": [0.17, 0.03],
                    "uv_scale": [1.0, 1.0],
                    "mirror_u": False,
                    "note": "叠加高分辨率印纹起伏",
                },
                {
                    "operation_id": "rim-op-03",
                    "source_kind": "manual_adjust",
                    "map_resolution": 128,
                    "scale": 0.0009,
                    "alpha": 1.0,
                    "uv_offset": [0.41, 0.11],
                    "uv_scale": [0.7, 0.7],
                    "mirror_u": False,
                    "note": "修复师手工微调陶土颗粒",
                },
            ],
        },
        "belly_spall": {
            "patch_candidate": "cand_belly_spall_symmetry_mirror",
            "displacement_sources": [
                {
                    "operation_id": "belly-op-01",
                    "source_kind": "symmetry_mapping",
                    "map_resolution": 256,
                    "scale": 0.0052,
                    "alpha": 1.0,
                    "uv_offset": [0.0, 0.0],
                    "uv_scale": [1.0, 1.0],
                    "mirror_u": True,
                    "note": "以对称侧腹部曲面纹理建立基础位移",
                },
                {
                    "operation_id": "belly-op-02",
                    "source_kind": "texture_reference",
                    "map_resolution": 512,
                    "scale": 0.0031,
                    "alpha": 0.5,
                    "uv_offset": [0.29, 0.07],
                    "uv_scale": [1.2, 0.9],
                    "mirror_u": False,
                    "note": "叠加拍印纹参考层",
                },
                {
                    "operation_id": "belly-op-03",
                    "source_kind": "manual_adjust",
                    "map_resolution": 128,
                    "scale": 0.0011,
                    "alpha": 1.0,
                    "uv_offset": [0.63, 0.19],
                    "uv_scale": [0.55, 0.55],
                    "mirror_u": False,
                    "note": "补片边缘手工微调",
                },
            ],
        },
    },
    "rendering": {
        "supersample": 1,
        "views": [
            {
                "view_id": "view_front",
                "azimuth_deg": 25.0,
                "elevation_deg": 12.0,
                "distance": 3.15,
                "target": [0.0, 0.0, 0.55],
                "fov_deg": 34.0,
            },
            {
                "view_id": "view_right",
                "azimuth_deg": 115.0,
                "elevation_deg": 8.0,
                "distance": 3.15,
                "target": [0.0, 0.0, 0.55],
                "fov_deg": 34.0,
            },
            {
                "view_id": "view_back",
                "azimuth_deg": 205.0,
                "elevation_deg": 11.0,
                "distance": 3.15,
                "target": [0.0, 0.0, 0.55],
                "fov_deg": 34.0,
            },
            {
                "view_id": "view_left",
                "azimuth_deg": 295.0,
                "elevation_deg": 9.0,
                "distance": 3.15,
                "target": [0.0, 0.0, 0.55],
                "fov_deg": 34.0,
            },
        ],
        "lights": [
            {
                "direction": [-0.55, -0.35, 0.75],
                "color": [1.0, 0.94, 0.84],
                "intensity": 1.05,
            },
            {
                "direction": [0.62, 0.28, 0.42],
                "color": [0.62, 0.72, 0.92],
                "intensity": 0.34,
            },
        ],
        "ambient": [0.16, 0.13, 0.11],
        "base_color": [0.64, 0.39, 0.25],
    },
}


def clone_config(config: dict | None = None) -> dict:
    return deepcopy(DEFAULT_CONFIG if config is None else config)


def source_label(kind: str) -> str:
    return SOURCE_LABELS.get(kind, kind)
