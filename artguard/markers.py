"""表面关键点标靶（高饱和彩色圆片）检测与亚像素中心估计。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .imgutil import connected_components
from .model import ArtworkModel

COLOR_TOL = 32          # RGB 最大通道差容差（调色板相邻色间距 ≥ ~40）
MIN_AREA_PX = 24        # 目标分辨率下最小标靶面积
MIN_CONFIDENCE = 0.35   # 组件颜色与调色板的最低吻合度，剔除背景误色块


@dataclass
class MarkerDetection:
    kp_id: str
    x: float
    y: float
    area: int
    confidence: float
    color: tuple[int, int, int]

    def to_dict(self) -> dict:
        return {
            "kp_id": self.kp_id,
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "area": self.area,
            "confidence": round(self.confidence, 4),
            "color": list(self.color),
        }


def detect_markers(rgb: np.ndarray, model: ArtworkModel, color_tol: int = COLOR_TOL) -> list[MarkerDetection]:
    """检测照片中全部标靶，每个关键点最多返回面积最大的候选。"""
    h, w = rgb.shape[:2]
    palette = np.array([kp.color for kp in model.points], dtype=np.int16)  # (K,3)
    kp_ids = [kp.kp_id for kp in model.points]

    img = rgb.astype(np.int16)
    # 逐调色板颜色计算最大通道差并累积最近色（避免 4D 临时数组）
    mind = np.full((h, w), 255, dtype=np.int16)
    nearest = np.zeros((h, w), dtype=np.int32)
    for k_idx, color in enumerate(palette):
        dist = np.abs(img - color[None, None, :]).max(axis=2)  # (H,W)
        better = dist < mind
        mind[better] = dist[better]
        nearest[better] = k_idx
    marker_mask = mind <= color_tol
    if not np.any(marker_mask):
        return []

    labels, count = connected_components(marker_mask)
    if count == 0:
        return []

    ys, xs = np.mgrid[0:h, 0:w]
    detections: dict[str, MarkerDetection] = {}
    for lab_id in range(1, count + 1):
        comp = labels == lab_id
        area = int(comp.sum())
        if area < MIN_AREA_PX:
            continue
        idx_votes = nearest[comp]
        vals, counts_v = np.unique(idx_votes, return_counts=True)
        k_idx = int(vals[np.argmax(counts_v)])
        kp_id = kp_ids[k_idx]
        # 用颜色接近程度加权的亚像素质心
        wgt = np.clip((color_tol - mind[comp]).astype(np.float64), 1.0, None)
        cx = float((xs[comp].astype(np.float64) * wgt).sum() / wgt.sum())
        cy = float((ys[comp].astype(np.float64) * wgt).sum() / wgt.sum())
        mean_color = tuple(int(c) for c in rgb[comp].mean(axis=0).round())
        confidence = float(np.clip(1.0 - mind[comp].mean() / color_tol, 0.0, 1.0))
        if confidence < MIN_CONFIDENCE:
            continue
        det = MarkerDetection(kp_id, cx, cy, area, confidence, mean_color)
        old = detections.get(kp_id)
        if old is None or area > old.area:
            detections[kp_id] = det
    return sorted(detections.values(), key=lambda d: d.kp_id)


def detection_mask(rgb_shape: tuple[int, int], detections: list[MarkerDetection], radius: int = 6) -> np.ndarray:
    """把检测到的标靶位置绘成小掩码（用于分割时强制保留关键点像素）。"""
    mask = np.zeros(rgb_shape, dtype=bool)
    h, w = rgb_shape
    yy, xx = np.mgrid[0:h, 0:w]
    for det in detections:
        mask |= (xx - det.x) ** 2 + (yy - det.y) ** 2 <= radius ** 2
    return mask
