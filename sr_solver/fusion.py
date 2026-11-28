"""非均匀插值 + 迭代反投影融合（业务需求 4）。

流程：
  1) 非均匀插值：对 HR 网格每个像素，在半径 R 内对采样点做高斯加权
     归一化卷积，得到初始估计 X0 与采样密度图；半径内无采样时扩大
     半径兜底，仍无则标记为空隙（gap，记录位置与原因）。
  2) 离群采样检测：采样值与初始估计的双线性预测偏差超过鲁棒阈值者
     标记为离群（记录位置与原因），剔除后重建 X0。
  3) 迭代反投影（IBP）：当前 HR 估计经 变换->模糊->降采样 模拟回各帧
     LR，误差反投影到参考网格加权累加更新；帧级权重取配准 NCC，
     采样密度参与归一化，抑制边缘振铃。
  4) 置信度图：由采样密度与最终反投影残差共同决定。

增量支持（业务需求 6/7 的精确性关键）：
  - normalized_convolution 是逐像素独立的局部算子，可用 update_mask
    只重算闭包内像素，结果与全量逐比特一致；
  - IBP 第 t 次迭代的闭包外像素取值必须与全量重建的轨迹一致——
    增量模式传入上一版轨迹 traj_old，闭包外按轨迹回放，
    闭包内重算，归纳可得与全量重建逐比特一致。
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import convolve, map_coordinates
from scipy.spatial import cKDTree

from .transforms import warp_image

INIT_RADIUS = 2.0
INIT_FALLBACK_RADIUS = 4.5
INIT_SIGMA = 1.0
OUTLIER_MIN_THR = 0.06
OUTLIER_K = 3.5


def _grid_points(hr_size: int):
    yy, xx = np.mgrid[0:hr_size, 0:hr_size]
    return xx.ravel().astype(float), yy.ravel().astype(float)


def normalized_convolution(xs, ys, zs, ws, hr_size,
                           radius=INIT_RADIUS,
                           fallback_radius=INIT_FALLBACK_RADIUS,
                           sigma=INIT_SIGMA, update_mask=None):
    """高斯加权归一化卷积插值。返回 (X0, density, gap_mask)。

    update_mask 不为 None 时仅计算掩膜内像素（掩膜外为 0）。
    邻居索引排序保证求和顺序确定（增量/全量逐比特一致的前提）。
    """
    tree = cKDTree(np.column_stack([xs, ys]))
    gx, gy = _grid_points(hr_size)
    pts = np.column_stack([gx, gy])
    if update_mask is not None:
        idx_list = np.flatnonzero(update_mask.ravel())
    else:
        idx_list = np.arange(pts.shape[0])

    X0 = np.zeros(pts.shape[0])
    density = np.zeros(pts.shape[0])
    gap = np.zeros(pts.shape[0], dtype=bool)

    def fill(j, nb):
        nb = np.sort(np.asarray(nb, dtype=np.int64))
        dx = xs[nb] - pts[j, 0]
        dy = ys[nb] - pts[j, 1]
        g = np.exp(-(dx * dx + dy * dy) / (2.0 * sigma * sigma))
        w = ws[nb] * g
        sw = w.sum()
        X0[j] = (w * zs[nb]).sum() / sw
        density[j] = sw

    neighbors = tree.query_ball_point(pts[idx_list], r=radius)
    miss = []
    for k, nb in enumerate(neighbors):
        if nb:
            fill(idx_list[k], nb)
        else:
            miss.append(k)
    if miss:
        miss_idx = idx_list[np.asarray(miss)]
        nb2 = tree.query_ball_point(pts[miss_idx], r=fallback_radius)
        for k, nb in enumerate(nb2):
            j = miss_idx[k]
            if nb:
                fill(j, nb)
            else:
                gap[j] = True
                X0[j] = 0.5  # 空隙占位（由置信度图标低）

    return (X0.reshape(hr_size, hr_size),
            density.reshape(hr_size, hr_size),
            gap.reshape(hr_size, hr_size))


def detect_outliers(xs, ys, zs, X0):
    """离群采样检测。返回 (outlier_mask, residuals, threshold)。"""
    pred = map_coordinates(X0, [ys, xs], order=1, mode="nearest")
    res = zs - pred
    med = float(np.median(res))
    mad = 1.4826 * float(np.median(np.abs(res - med)))
    thr = max(OUTLIER_K * mad, OUTLIER_MIN_THR)
    flag = np.abs(res - med) > thr
    return flag, res, thr


def downsample(hr, scale):
    h, w = hr.shape
    return hr.reshape(h // scale, scale, w // scale, scale).mean(axis=(1, 3))


def upsample_nearest(lr, scale):
    return np.repeat(np.repeat(lr, scale, axis=0), scale, axis=1)


def _correction(X, lr_frames, M_hr_list, confs, psf, scale):
    """一次 模拟->误差->反投影，返回加权修正场与平均绝对误差场。"""
    C = np.zeros_like(X)
    W = np.zeros_like(X)
    E_acc = np.zeros_like(X)
    for i in range(lr_frames.shape[0]):
        Y = warp_image(X, M_hr_list[i], order=1)
        B = convolve(Y, psf, mode="nearest")
        sim = downsample(B, scale)
        err = lr_frames[i] - sim
        E = upsample_nearest(err, scale)
        Eb = convolve(E, psf, mode="nearest")
        Ci = warp_image(Eb, np.linalg.inv(M_hr_list[i]), order=1)
        Ea = warp_image(np.abs(Eb), np.linalg.inv(M_hr_list[i]), order=1)
        C += confs[i] * Ci
        W += confs[i]
        E_acc += confs[i] * Ea
    W = np.maximum(W, 1e-9)
    return C / W, E_acc / W


def ibp(X0, lr_frames, M_hr_list, confs, psf, scale,
        iters=8, lam=0.5, update_mask=None, traj_old=None):
    """迭代反投影融合。

    增量模式（update_mask 与 traj_old 同时给出）：
      第 t 次迭代闭包外像素取 traj_old[t]（与全量重建轨迹一致），
      仅闭包内像素累积更新。
    返回 (X_final, backproj_err, traj)，traj 含 iters+1 张图。
    """
    if update_mask is not None:
        assert traj_old is not None and len(traj_old) == iters + 1
        X = np.where(update_mask, X0, traj_old[0])
    else:
        X = X0.copy()
    traj = [X.copy()]
    back_err = np.zeros_like(X)
    for t in range(iters):
        if update_mask is not None:
            X_base = np.where(update_mask, X, traj_old[t])
        else:
            X_base = X
        upd, back_err = _correction(X_base, lr_frames, M_hr_list,
                                    confs, psf, scale)
        if update_mask is not None:
            X = np.where(update_mask, X_base + lam * upd, X)
        else:
            X = X_base + lam * upd
        traj.append(X.copy())
    if update_mask is not None:
        X = np.where(update_mask, X, traj_old[-1])
    return X, back_err, traj


def confidence_map(density, backproj_err, n_frames):
    """重建置信度：采样密度因子 × 残差因子。"""
    d0 = 0.5 * n_frames
    dens_factor = 1.0 - np.exp(-density / max(d0, 1e-9))
    res_factor = np.exp(-((backproj_err / 0.05) ** 2))
    return np.clip(dens_factor * res_factor, 0.0, 1.0)
