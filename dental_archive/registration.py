"""依据牙位特征点的仿射配准与底图融合。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import ERR_DIMENSION, ERR_LANDMARK, require
from .geometry import affine_apply, affine_fit, invert_affine, warp_image, warp_mask


@dataclass
class RegistrationResult:
    matrix: np.ndarray              # 2x3 design -> photo
    inv_matrix: np.ndarray
    residuals: np.ndarray           # 每个特征点的欧氏残差（像素）
    residual_stats: dict
    outlier_indices: list[int]
    fused_image: np.ndarray         # uint8 RGB 归档底图
    fused_edge_mask: np.ndarray     # 与底图同尺寸、同像素网格
    photo_edge_mask: np.ndarray     # 照片侧真值掩码（度量锚点，同一网格）


def inject_outliers(photo_landmarks: np.ndarray, count: int,
                    magnitude_px: float, seed: int) -> tuple[np.ndarray, list[int]]:
    """在照片侧特征点上注入确定性离群偏移，用于检验残差敏感性。"""
    require(0 <= count < len(photo_landmarks), ERR_LANDMARK,
            f"离群点数量须在 [0, 特征点数-1]，收到 {count}")
    rng = np.random.default_rng(np.random.PCG64(seed & 0xFFFFFFFF))
    shifted = photo_landmarks.astype(np.float64).copy()
    indices = rng.choice(len(photo_landmarks), size=count, replace=False).tolist()
    for idx in indices:
        angle = rng.uniform(0, 2 * np.pi)
        shifted[idx] += magnitude_px * np.array([np.cos(angle), np.sin(angle)])
    return shifted, sorted(int(i) for i in indices)


def register_and_fuse(design: np.ndarray, photo: np.ndarray,
                      design_edge_mask: np.ndarray, photo_edge_mask: np.ndarray,
                      design_landmarks: np.ndarray, photo_landmarks: np.ndarray,
                      outlier_indices: list[int] | None = None) -> RegistrationResult:
    """估计仿射并把设计图融合到照片上。

    底图用双线性反向扭曲；掩码用最近邻反向扭曲，二者共用同一整数网格，
    因此融合掩码与底图不存在半像素错位。
    """
    outlier_indices = outlier_indices or []
    require(design_landmarks.shape == photo_landmarks.shape
            and design_landmarks.shape[0] >= 3, ERR_LANDMARK,
            "两套特征点形状不一致或点数少于 3")
    require(photo_edge_mask.shape == photo.shape[:2], ERR_DIMENSION,
            f"照片边缘掩码尺寸 {photo_edge_mask.shape} 与底图 {photo.shape[:2]} 不符")
    require(design_edge_mask.shape == design.shape[:2], ERR_DIMENSION,
            f"设计边缘掩码尺寸 {design_edge_mask.shape} 与设计图 {design.shape[:2]} 不符")
    full_matrix = affine_fit(design_landmarks, photo_landmarks)
    # 残差基于全点最小二乘结果，保证注入的离群偏移能在统计中显形；
    # 实际融合使用剔除离群点后的稳健拟合，避免个别坏点拉偏整体配准。
    predicted = affine_apply(full_matrix, design_landmarks)
    residuals = np.linalg.norm(predicted - photo_landmarks, axis=1)
    inlier_mask = np.ones(len(residuals), dtype=bool)
    inlier_mask[outlier_indices] = False
    matrix = (affine_fit(design_landmarks[inlier_mask], photo_landmarks[inlier_mask])
              if outlier_indices else full_matrix)
    inv_matrix = invert_affine(matrix)
    residual_stats = {
        "max_px": round(float(np.max(residuals)), 6),
        "mean_px": round(float(np.mean(residuals)), 6),
        "rms_px": round(float(np.sqrt(np.mean(residuals**2))), 6),
        "inlier_rms_px": round(float(np.sqrt(np.mean(residuals[inlier_mask] ** 2))), 6),
        "outlier_rms_px": round(float(
            np.sqrt(np.mean(residuals[outlier_indices] ** 2)) if outlier_indices else 0.0), 6),
        "robust_fit_inlier_count": int(np.count_nonzero(inlier_mask)),
        "full_fit_matrix": np.round(full_matrix, 8).tolist(),
        "robust_fit_matrix": np.round(matrix, 8).tolist(),
        "per_point_residual_px": np.round(residuals, 6).tolist(),
        "outlier_indices": list(outlier_indices),
    }

    rows, cols = photo.shape[:2]
    warped_design = warp_image(design, inv_matrix, (rows, cols))
    warped_mask = warp_mask(design_edge_mask, inv_matrix, (rows, cols))

    alpha = (warped_mask > 0)[..., None].astype(np.float64) * 0.45
    fused = np.rint(photo.astype(np.float64) * (1 - alpha)
                    + warped_design.astype(np.float64) * alpha)
    fused_image = np.clip(fused, 0, 255).astype(np.uint8)

    # 融合边缘掩码：照片侧真值掩码与设计侧扭曲掩码在同一网格取并集，编号保留。
    fused_edge_mask = np.maximum(photo_edge_mask, warped_mask)
    require(fused_edge_mask.shape == (rows, cols), ERR_LANDMARK,
            "融合掩码与底图尺寸不一致")
    return RegistrationResult(matrix, inv_matrix, residuals, residual_stats,
                              list(outlier_indices), fused_image, fused_edge_mask,
                              photo_edge_mask)
