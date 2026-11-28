"""对齐采样堆叠构建（业务需求 3）。

依据亚像素配准结果，把每个低分辨率帧的每个像素映射到参考帧的
高分辨率网格，形成非均匀采样点集合；越界采样被标记并排除出融合。
离群采样与空隙的标记在 fusion 中完成。
"""

from __future__ import annotations

import numpy as np

from .transforms import apply_to_points, lr_to_hr_matrix


def hr_matrix(reg_matrix_lr: np.ndarray, scale: int) -> np.ndarray:
    """把 LR 坐标系的配准矩阵换算到 HR 坐标系。"""
    S = lr_to_hr_matrix(scale)
    return S @ reg_matrix_lr @ np.linalg.inv(S)


def frame_samples(lr_frame: np.ndarray, M_hr: np.ndarray, conf: float,
                  frame_idx: int, scale: int, hr_size: int) -> dict:
    """单帧采样：LR 像素中心 -> 帧 HR 坐标 -> 参考 HR 坐标。"""
    h_lr, w_lr = lr_frame.shape
    S = lr_to_hr_matrix(scale)
    uu, vv = np.meshgrid(np.arange(w_lr, dtype=float),
                         np.arange(h_lr, dtype=float))
    px, py = apply_to_points(S, uu.ravel(), vv.ravel())
    qx, qy = apply_to_points(M_hr, px, py)
    inbounds = (qx >= 0.0) & (qx <= hr_size - 1) & \
               (qy >= 0.0) & (qy <= hr_size - 1)
    n = qx.size
    return {
        "xs": qx, "ys": qy,
        "zs": lr_frame.ravel(),
        "ws": np.full(n, float(np.clip(conf, 0.0, 1.0))),
        "frame": np.full(n, frame_idx, dtype=np.int32),
        "inbounds": inbounds,
    }


def build_stack(lr_frames: np.ndarray, regs: list[dict], scale: int,
                hr_size: int) -> dict:
    """构建多帧采样堆叠（逐帧独立计算后拼接，帧 i 占据连续切片）。"""
    n_frames = lr_frames.shape[0]
    parts = []
    M_hr_list = []
    for i in range(n_frames):
        M_hr = hr_matrix(regs[i]["matrix"], scale)
        M_hr_list.append(M_hr)
        parts.append(frame_samples(lr_frames[i], M_hr, regs[i]["ncc"],
                                   i, scale, hr_size))
    return {
        "xs": np.concatenate([p["xs"] for p in parts]),
        "ys": np.concatenate([p["ys"] for p in parts]),
        "zs": np.concatenate([p["zs"] for p in parts]),
        "ws": np.concatenate([p["ws"] for p in parts]),
        "frame": np.concatenate([p["frame"] for p in parts]),
        "inbounds": np.concatenate([p["inbounds"] for p in parts]),
        "M_hr": M_hr_list,
    }
