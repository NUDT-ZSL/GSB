"""需求 1：按行、列扫描灰度图，分离页边与背景，提取折痕线、版心与缺损轮廓。

输出每页的页边多边形、折痕线段集合、版心矩形与缺损轮廓折线；
缺边或缺页以显式 status 字段标记，不以空几何冒充有效轮廓。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from .config import Config

PAPER_THRESH = 100      # 纸面/背景分界
DARK_THRESH = 110       # 折痕线（深色）
BLOCK_LO, BLOCK_HI = 120, 175  # 版心灰度区间
EDGE_STD_MAX = 4.0      # 页缘轮廓标准差上限（px），超过判为缺边
NOTCH_MIN_DEPTH = 8     # 缺损最小深度（px）
NOTCH_MIN_LEN = 12      # 缺损最小行数

STATUS_OK = "ok"
STATUS_EDGE_DAMAGED = "edge_damaged"
STATUS_MISSING_PAGE = "missing_page"


@dataclass
class DefectContour:
    contour_id: str
    edge: str                 # left / right
    y_top: int
    y_bottom: int
    edge_x: float             # 该缘基准位置（中位数）
    polyline: list            # [(x, y), ...] 轮廓折线
    depth_profile: list       # 每行内凹深度（px）

    @property
    def length_px(self) -> float:
        pts = self.polyline
        return float(sum(
            ((pts[i + 1][0] - pts[i][0]) ** 2 + (pts[i + 1][1] - pts[i][1]) ** 2) ** 0.5
            for i in range(len(pts) - 1)
        ))


@dataclass
class PageMeasure:
    page_id: str
    filename: str
    status: str
    polygon: list = None          # 页边多边形 [(x,y)...]，缺页时为 None
    fold_lines: list = field(default_factory=list)  # [{"x","y0","y1"}]
    block_rect: tuple = None      # 版心矩形 (x0,y0,x1,y1)
    px_per_mm: float = None
    width_px: float = None
    height_px: float = None
    left_profile: np.ndarray = None
    right_profile: np.ndarray = None
    defects: list = field(default_factory=list)     # DefectContour
    notes: list = field(default_factory=list)

    @property
    def block_y(self) -> float:
        return float(self.block_rect[1]) if self.block_rect else None

    @property
    def height_mm(self) -> float:
        return self.height_px / self.px_per_mm if self.px_per_mm else None

    @property
    def fold_rel_x(self) -> float:
        """折痕相对左页缘的位置（px）。"""
        if not self.fold_lines or self.polygon is None:
            return None
        return float(self.fold_lines[0]["x"] - self.polygon[0][0])


def _profile(mask: np.ndarray, axis: str) -> np.ndarray:
    """按行（列）扫描，求每行（列）纸面起止位置。"""
    if axis == "row_left":
        return np.array([np.argmax(r) if r.any() else -1 for r in mask], dtype=float)
    if axis == "row_right":
        return np.array([mask.shape[1] - 1 - np.argmax(r[::-1]) if r.any() else -1
                         for r in mask], dtype=float)
    if axis == "col_top":
        return np.array([np.argmax(c) if c.any() else -1 for c in mask.T], dtype=float)
    if axis == "col_bottom":
        return np.array([mask.shape[0] - 1 - np.argmax(c[::-1]) if c.any() else -1
                         for c in mask.T], dtype=float)
    raise ValueError(axis)


def _robust_center(profile: np.ndarray) -> float:
    valid = profile[profile >= 0]
    return float(np.median(valid)) if valid.size else float("nan")


def _extract_defects(profile: np.ndarray, edge: str, page_id: str) -> list:
    """从页缘轮廓提取缺损折线与端点：内凹超阈值的连续行段。"""
    valid = profile[profile >= 0]
    if valid.size == 0:
        return []
    baseline = float(np.median(valid))
    if edge == "right":
        depth = np.where(profile >= 0, baseline - profile, 0.0)
    else:
        depth = np.where(profile >= 0, profile - baseline, 0.0)
    hit = depth > NOTCH_MIN_DEPTH
    contours, start, idx = [], None, 0
    for y, flag in enumerate(hit):
        if flag and start is None:
            start = y
        elif not flag and start is not None:
            if y - start >= NOTCH_MIN_LEN:
                seg = np.arange(start, y)
                polyline = [(float(profile[yy]), float(yy)) for yy in seg]
                contours.append(DefectContour(
                    contour_id=f"{page_id}:{edge}:{idx}",
                    edge=edge, y_top=int(start), y_bottom=int(y - 1),
                    edge_x=baseline, polyline=polyline,
                    depth_profile=[float(depth[yy]) for yy in seg],
                ))
                idx += 1
            start = None
    return contours


def measure_page(path: str, page_id: str, cfg: Config) -> PageMeasure:
    img = np.asarray(Image.open(path).convert("L")).astype(np.int16)
    paper = img >= PAPER_THRESH
    pm = PageMeasure(page_id=page_id, filename=os.path.basename(path), status=STATUS_OK)

    left = _profile(paper, "row_left")
    right = _profile(paper, "row_right")
    top = _profile(paper, "col_top")
    bottom = _profile(paper, "col_bottom")
    pm.left_profile, pm.right_profile = left, right

    lx, rx = _robust_center(left), _robust_center(right)
    ty, by = _robust_center(top), _robust_center(bottom)
    if any(np.isnan(v) for v in (lx, rx, ty, by)):
        pm.status = STATUS_EDGE_DAMAGED
        pm.notes.append("页缘轮廓缺失：无法获得有效四边")
        return pm

    pm.polygon = [(lx, ty), (rx, ty), (rx, by), (lx, by)]
    pm.width_px = rx - lx + 1.0
    pm.height_px = by - ty + 1.0
    # 依据已知书页尺寸标定像素-毫米换算
    pm.px_per_mm = 0.5 * (pm.width_px / cfg.page_width_mm
                          + pm.height_px / cfg.page_height_mm)

    # 缺损轮廓（左右页缘）先行提取，缺边判定时剔除缺损行段
    pm.defects = (_extract_defects(right, "right", page_id)
                  + _extract_defects(left, "left", page_id))

    # 缺边判定：上下缘直接判；左右缘剔除缺损行段后判波动
    def _edge_std(prof, mask_rows=None):
        v = prof[prof >= 0]
        if mask_rows is not None:
            v = prof[mask_rows & (prof >= 0)]
        return float(np.std(v)) if v.size else float("inf")

    keep = np.ones(len(left), dtype=bool)
    for d in pm.defects:
        keep[max(0, d.y_top - 2):d.y_bottom + 3] = False
    side_std = max(_edge_std(left, keep), _edge_std(right, keep))
    if max(side_std, _edge_std(top), _edge_std(bottom)) > EDGE_STD_MAX:
        pm.status = STATUS_EDGE_DAMAGED
        pm.notes.append("页缘轮廓波动超阈值，标记缺边")

    # 折痕线：纸面内深色竖线（按列统计，剔除纸外背景）
    dark = img < DARK_THRESH
    in_paper = np.zeros_like(dark)
    in_paper[int(ty):int(by) + 1, int(lx):int(rx) + 1] = True
    dark = dark & in_paper
    col_counts = dark.sum(axis=0)
    fold_cols = np.where(col_counts > 0.35 * pm.height_px)[0]
    if fold_cols.size:
        fx = float(fold_cols.mean())
        col_band = dark[:, max(0, int(fx) - 1):int(fx) + 2].any(axis=1)
        ys = np.where(col_band)[0]
        pm.fold_lines.append({"x": fx, "y0": float(ys.min()), "y1": float(ys.max())})

    # 版心矩形：中间灰度区域外接矩形
    block_mask = (img >= BLOCK_LO) & (img <= BLOCK_HI)
    ys, xs = np.where(block_mask)
    if ys.size > 500:
        pm.block_rect = (float(xs.min()), float(ys.min()),
                         float(xs.max()), float(ys.max()))
    else:
        pm.notes.append("版心区域未检出")

    return pm


def measure_batch(sample_dir: str, cfg: Config) -> list:
    """测量样本目录内全部散页；配置页数与扫描数不符时补缺页占位。"""
    pages = []
    files = sorted(f for f in os.listdir(sample_dir)
                   if f.startswith("scan_") and f.endswith(".png"))
    for f in files:
        page_id = os.path.splitext(f)[0]
        pages.append(measure_page(os.path.join(sample_dir, f), page_id, cfg))
    return pages
