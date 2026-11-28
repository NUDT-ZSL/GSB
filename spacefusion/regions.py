"""前景/背景/光晕/边缘分区与区域统计。"""

import os

import numpy as np

from .config import (
    REGION_BACKGROUND,
    REGION_EDGE,
    REGION_FOREGROUND,
    REGION_HALO,
)


def load_frame_assets(workdir: str, frame: int) -> dict:
    """读取某帧持久化的图像、真值、模糊核与元数据。"""
    base = os.path.join(workdir, "frames", f"frame_{frame:04d}")
    assets = {
        "image": np.load(os.path.join(base, "image.npy")),
        "reference": np.load(os.path.join(base, "reference.npy")),
        "region_map": np.load(os.path.join(base, "region_map.npy")),
        "foreground_mask": np.load(
            os.path.join(base, "foreground_mask.npy")
        ),
        "body_mask": np.load(os.path.join(base, "body_mask.npy")),
        "halo_mask": np.load(os.path.join(base, "halo_mask.npy")),
        "halo_luma_truth": np.load(
            os.path.join(base, "halo_luma_truth.npy")
        ),
        "motion_kernel": np.load(os.path.join(base, "motion_kernel.npy")),
        "luma_hist": np.load(os.path.join(base, "luma_hist.npy")),
        "halo_luma_hist": np.load(
            os.path.join(base, "halo_luma_hist.npy")
        ),
    }
    return assets


def region_masks(region_map: np.ndarray) -> dict:
    """由解析区域图导出四类布尔掩码。"""
    return {
        "background": region_map == REGION_BACKGROUND,
        "halo": region_map == REGION_HALO,
        "foreground": region_map == REGION_FOREGROUND,
        "edge": region_map == REGION_EDGE,
        # 业务口径的前景（含边缘带）与背景（不含光晕）
        "foreground_total": np.isin(
            region_map, [REGION_FOREGROUND, REGION_EDGE]
        ),
        "background_total": region_map == REGION_BACKGROUND,
    }


REGION_BASIS = (
    "区域由解析真值直接给出：航天器多边形按当前位姿栅格化得到前景，"
    "前景轮廓的 1 像素邻域为边缘带，挂载于航天器的光晕按径向衰减阈值"
    "得到光晕区，其余为星空背景；优先级 边缘 > 前景 > 光晕 > 背景。"
)


def region_pixel_counts(region_map: np.ndarray) -> dict:
    return {
        "background": int(np.count_nonzero(region_map == REGION_BACKGROUND)),
        "halo": int(np.count_nonzero(region_map == REGION_HALO)),
        "foreground": int(np.count_nonzero(region_map == REGION_FOREGROUND)),
        "edge": int(np.count_nonzero(region_map == REGION_EDGE)),
    }
