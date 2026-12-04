"""依据几何/切面标注分割重绘区与保护掩码，并输出边界、面积与交叠统计。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import bbox_of, boundary_pixels
from .generator import Sample


@dataclass
class MaskReport:
    repaint_mask: np.ndarray
    protected_mask: np.ndarray
    repaint_boundary: np.ndarray     # (N,2) (y,x)
    protected_boundary: np.ndarray
    repaint_area: int
    protected_area: int
    repaint_bbox: tuple
    protected_bbox: tuple
    overlap_count: int               # 重绘区与保护掩码交叠像素数
    overlap_positions: np.ndarray    # (K,2) (y,x)


def build_masks(sample: Sample) -> MaskReport:
    repaint = sample.repaint_mask.copy()
    protected = sample.protected_mask.copy()

    repaint_boundary = boundary_pixels(repaint)
    protected_boundary = boundary_pixels(protected)

    overlap = repaint & protected
    overlap_positions = np.argwhere(overlap)

    return MaskReport(
        repaint_mask=repaint,
        protected_mask=protected,
        repaint_boundary=repaint_boundary,
        protected_boundary=protected_boundary,
        repaint_area=int(repaint.sum()),
        protected_area=int(protected.sum()),
        repaint_bbox=bbox_of(repaint),
        protected_bbox=bbox_of(protected),
        overlap_count=int(overlap.sum()),
        overlap_positions=overlap_positions,
    )
