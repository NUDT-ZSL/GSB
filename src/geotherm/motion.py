"""确定性运动估计与残差能量。

所有估计均为纯 NumPy 整数像素搜索，固定遍历顺序与严格小于比较保证
同一输入两次运行得到逐元素一致的结果（无随机数、无字典序漂移）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _to_float(a: np.ndarray) -> np.ndarray:
    return a.astype(np.float64, copy=False)


def shift_content(img: np.ndarray, dy: int, dx: int, fill: float = 0.0) -> np.ndarray:
    """按“内容平移 (dy,dx)”返回平移后的图像：out[y,x] = img[y-dy, x-dx]。

    越界区域用 fill 填充；用于运动补偿残差计算。
    """
    img = _to_float(img)
    h, w = img.shape
    out = np.full_like(img, fill, dtype=np.float64)
    y0, y1 = max(0, dy), min(h, h + dy)
    x0, x1 = max(0, dx), min(w, w + dx)
    if y1 > y0 and x1 > x0:
        out[y0:y1, x0:x1] = img[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
    return out


@dataclass(frozen=True)
class ShiftEstimate:
    dy: int
    dx: int
    sad: float
    mse: float
    overlap_pixels: int


def estimate_shift(a: np.ndarray, b: np.ndarray, radius: int = 4) -> ShiftEstimate:
    """全局整数平移估计：在 [-radius, radius]^2 内最小化重叠区平均 SAD。

    平局时按 (|dy|+|dx|, dy, dx) 取最先出现者，保证确定性。
    """
    a = _to_float(a)
    b = _to_float(b)
    h, w = a.shape
    best: ShiftEstimate | None = None
    for dy in range(-radius, radius + 1):
        y0, y1 = max(0, dy), min(h, h + dy)
        a_y0, a_y1 = y0 - dy, y1 - dy
        for dx in range(-radius, radius + 1):
            x0, x1 = max(0, dx), min(w, w + dx)
            a_x0, a_x1 = x0 - dx, x1 - dx
            if y1 <= y0 or x1 <= x0:
                continue
            b_sel = b[y0:y1, x0:x1]
            a_sel = a[a_y0:a_y1, a_x0:a_x1]
            diff = b_sel - a_sel
            count = int(diff.size)
            sad = float(np.mean(np.abs(diff)))
            mse = float(np.mean(diff * diff))
            candidate = ShiftEstimate(dy, dx, sad, mse, count)
            key = (sad, abs(dy) + abs(dx), dy, dx)
            if best is None or key < (best.sad, abs(best.dy) + abs(best.dx), best.dy, best.dx):
                best = candidate
    assert best is not None
    return best


def residual_energy(a: np.ndarray, b: np.ndarray, radius: int = 2) -> tuple[float, ShiftEstimate]:
    """对相邻场图像做运动估计并返回运动补偿残差能量（MSE，float64）。"""
    est = estimate_shift(a, b, radius=radius)
    return est.mse, est


@dataclass
class BlockMotionResult:
    vectors_y: np.ndarray  # 每块纵向位移（场行单位）
    vectors_x: np.ndarray  # 每块横向位移（列单位）
    block_mse: np.ndarray  # 每块补偿后 MSE
    grid_rows: int
    grid_cols: int
    block_size: int

    @property
    def median_field_norm(self) -> float:
        return float(np.median(np.hypot(self.vectors_y, self.vectors_x)))

    def median_recon_px(self, vertical_pitch: int = 2) -> float:
        """把场行位移换算到重建帧像素网格：场行间距对应重建帧 2 行。"""
        norms = np.hypot(vertical_pitch * self.vectors_y.astype(np.float64),
                         self.vectors_x.astype(np.float64))
        return float(np.median(norms))


def block_motion(a: np.ndarray, b: np.ndarray, block_size: int = 8,
                 radius: int = 8) -> BlockMotionResult:
    """非重叠块匹配运动估计（确定性），返回逐块矢量与补偿残差。"""
    a = _to_float(a)
    b = _to_float(b)
    h, w = a.shape
    grid_rows = h // block_size
    grid_cols = w // block_size
    vy = np.zeros((grid_rows, grid_cols), dtype=np.int64)
    vx = np.zeros((grid_rows, grid_cols), dtype=np.int64)
    mse = np.zeros((grid_rows, grid_cols), dtype=np.float64)
    for br in range(grid_rows):
        y0 = br * block_size
        y1 = y0 + block_size
        for bc in range(grid_cols):
            x0 = bc * block_size
            x1 = x0 + block_size
            ab = a[y0:y1, x0:x1]
            bb = b[y0:y1, x0:x1]
            best_mse = np.inf
            best_dy = best_dx = 0
            best_key = None
            for dy in range(-radius, radius + 1):
                sy0, sy1 = max(0, dy), min(block_size, block_size + dy)
                asy0, asy1 = sy0 - dy, sy1 - dy
                for dx in range(-radius, radius + 1):
                    sx0, sx1 = max(0, dx), min(block_size, block_size + dx)
                    asx0, asx1 = sx0 - dx, sx1 - dx
                    if sy1 <= sy0 or sx1 <= sx0:
                        continue
                    diff = bb[sy0:sy1, sx0:sx1] - ab[asy0:asy1, asx0:asx1]
                    cur_mse = float(np.mean(diff * diff))
                    key = (cur_mse, abs(dy) + abs(dx), dy, dx)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_mse = cur_mse
                        best_dy, best_dx = dy, dx
            vy[br, bc] = best_dy
            vx[br, bc] = best_dx
            mse[br, bc] = best_mse
    return BlockMotionResult(vy, vx, mse, grid_rows, grid_cols, block_size)
