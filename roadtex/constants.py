"""Stable defaults shared by the generator, processing pipeline and tests."""

from __future__ import annotations

SCHEMA_VERSION = "1.0"

DEFAULT_SEED = 20261130
DEFAULT_IMAGE_SIZE = (480, 360)
DEFAULT_ATLAS_SIZE = (320, 320)
DEFAULT_VIEW_COUNT = 6

WORLD_X_MIN = -9.0
WORLD_X_MAX = 9.0
WORLD_Y_MIN = 0.0
WORLD_Y_MAX = 18.0
ROAD_WORLD_Y_MAX = 13.5

MARKING_NAMES = {
    1: "lane_left",
    2: "lane_center",
    3: "lane_right",
    4: "stop_line",
    5: "arrow_left",
    6: "arrow_straight",
    7: "arrow_right",
}

DEFAULT_THRESHOLDS = {
    "min_view_coverage": 2,
    "mean_reprojection_residual_px": 0.52,
    "max_reprojection_residual_px": 0.76,
    "marking_edge_mean_px": 1.10,
    "marking_edge_max_px": 7.50,
    "stain_residual_max": 0.115,
    "reflection_suppression_min": 0.62,
    "ssim_min": 0.780,
    "facility_ssim_min": 0.780,
    "specular_residual_luma": 0.038,
    "stain_conflict_margin_px": 2,
}

DEFAULT_PARAMETERS = {
    "patch_size": 9,
    "donor_search_radius": 52,
    "donor_stride": 2,
    "patch_color_weight": 1.0,
    "patch_label_weight": 0.18,
    "patch_orientation_weight": 0.10,
    "patch_distance_weight": 0.015,
    "edge_band_radius": 2,
    "edge_guided_blend": 0.84,
    "surface_sharpen_gain": 1.0,
    "view_sharpen_gain": 0.40,
    "diffuse_outlier_k": 1.35,
    "diffuse_outlier_floor": 0.032,
    "specular_local_radius": 2,
    "specular_local_floor": 0.020,
    "ssim_window": 7,
    "incremental_halo": 14,
}

DEFAULT_GENERATOR_OPTIONS = {
    "view_count": DEFAULT_VIEW_COUNT,
    "image_width": DEFAULT_IMAGE_SIZE[0],
    "image_height": DEFAULT_IMAGE_SIZE[1],
    "atlas_width": DEFAULT_ATLAS_SIZE[0],
    "atlas_height": DEFAULT_ATLAS_SIZE[1],
}

ERROR_CODES = {
    "E_SCHEMA": "输入清单或字段结构非法",
    "E_CAMERA_INTRINSICS_SHAPE": "相机内参维度非法",
    "E_CAMERA_EXTRINSICS_SHAPE": "相机外参维度非法",
    "E_CAMERA_VALUE": "相机参数含非有限值或退化变换",
    "E_IMAGE_MISSING": "输入图像缺失",
    "E_IMAGE_SIZE": "图像尺寸非法或与清单不一致",
    "E_MASK_SIZE": "掩码尺寸与对应图像不一致",
    "E_MASK_VALUE": "掩码编号或像素值超出约定范围",
    "E_MASK_CONFLICT": "污渍掩码与标线掩码重叠冲突",
    "E_SURFACE_HOLE": "参数化表面存在无观测覆盖空洞",
    "E_NUMERIC": "处理过程出现非有限值",
    "E_OUTPUT_EXISTS": "输出目录已存在且未允许覆盖",
    "E_INCREMENTAL_BASE": "增量重算基线状态缺失或与数据集不匹配",
}
