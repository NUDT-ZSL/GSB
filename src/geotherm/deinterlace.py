"""按运动量自适应去交错：低运动场合并，高运动运动补偿空域插值。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .motion import BlockMotionResult, estimate_shift, block_motion, shift_content

METHOD_MERGE = "field_merge"
METHOD_MC_SPATIAL = "mc_spatial"
METHOD_CODES = {METHOD_MERGE: 0, METHOD_MC_SPATIAL: 1}


@dataclass
class FrameMotion:
    motion_recon_px: float
    motion_field_rows: float
    block: BlockMotionResult
    global_dy: int
    global_dx: int
    earlier_is_odd: bool


def estimate_frame_motion(odd_field: np.ndarray, even_field: np.ndarray,
                          order_code: int, block_size: int = 8,
                          radius: int = 8) -> FrameMotion:
    """在正确行序的帧上估计两个场内的运动量。

    order_code=0(odd_first) 时较早场为奇场 O；order_code=1 时较早场为偶场 E。
    块匹配矢量以“场行”为单位，纵向按重建帧行距 2 换算为重建像素运动量。
    """
    earlier = odd_field if order_code == 0 else even_field
    later = even_field if order_code == 0 else odd_field
    earlier_f = earlier.astype(np.float64)
    later_f = later.astype(np.float64)
    block = block_motion(earlier_f, later_f, block_size=block_size, radius=radius)
    glob = estimate_shift(earlier_f, later_f, radius=radius)
    return FrameMotion(
        motion_recon_px=block.median_recon_px(vertical_pitch=2),
        motion_field_rows=block.median_field_norm,
        block=block,
        global_dy=glob.dy,
        global_dx=glob.dx,
        earlier_is_odd=(order_code == 0),
    )


def spatial_interp_full(field: np.ndarray, parity: int) -> np.ndarray:
    """把 h×W 场沿纵向线性插值为 H=2h 全高图像。

    parity=0：该场位于重建帧 0-based 偶数行（奇场）；
    parity=1：该场位于奇数行（偶场）。缺失行用相邻同场行均值，边界复制。
    """
    field_f = field.astype(np.float64)
    h, w = field_f.shape
    full = np.empty((2 * h, w), dtype=np.float64)
    if parity == 0:
        full[0::2, :] = field_f
        for k in range(h - 1):
            full[2 * k + 1, :] = 0.5 * (field_f[k, :] + field_f[k + 1, :])
        full[2 * h - 1, :] = field_f[h - 1, :]
    else:
        full[1::2, :] = field_f
        full[0, :] = field_f[0, :]
        for k in range(1, h):
            full[2 * k, :] = 0.5 * (field_f[k - 1, :] + field_f[k, :])
    return full


def mc_spatial_deinterlace(odd_field: np.ndarray, even_field: np.ndarray,
                           order_code: int, fm: FrameMotion,
                           earlier_weight: float = 0.5) -> np.ndarray:
    """运动补偿空域插值去交错。

    1. 两个场分别做纵向空域插值得到全高图像（不跨场混合行，消除交错锯齿）；
    2. 用块匹配/全局运动矢量把较晚场的插值图像对齐到较早场时间；
    3. 按权重融合两场，输出 uint8 重建网格帧。
    """
    if order_code == 0:
        earlier, later = odd_field, even_field
        p_earlier, p_later = 0, 1
    else:
        earlier, later = even_field, odd_field
        p_earlier, p_later = 1, 0

    bob_earlier = spatial_interp_full(earlier, p_earlier)
    bob_later = spatial_interp_full(later, p_later)

    # 场行位移 -> 重建帧像素网格位移：场行 k 对应重建行 2k+p。
    v_y_full = 2 * fm.global_dy + (p_later - p_earlier)
    aligned_later = shift_content(bob_later, -int(v_y_full), -int(fm.global_dx))

    weight_e = float(np.clip(earlier_weight, 0.0, 1.0))
    fused = weight_e * bob_earlier + (1.0 - weight_e) * aligned_later
    return np.clip(np.rint(fused), 0, 255).astype(np.uint8)


def deinterlace_frame(recon: np.ndarray, odd_field: np.ndarray, even_field: np.ndarray,
                      order_code: int, motion_px: float, threshold: float,
                      block_size: int, radius: int, earlier_weight: float
                      ) -> tuple[np.ndarray, str, FrameMotion | None]:
    """按运动量阈值选择去交错方式，返回 (去交错帧 uint8, 方式名, 运动估计)。"""
    fm = estimate_frame_motion(odd_field, even_field, order_code,
                                block_size=block_size, radius=radius)
    if motion_px <= threshold:
        return np.ascontiguousarray(recon), METHOD_MERGE, fm
    out = mc_spatial_deinterlace(odd_field, even_field, order_code, fm, earlier_weight)
    return out, METHOD_MC_SPATIAL, fm
