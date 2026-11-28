"""确定性动作序列生成器（业务需求 1）。

按固定种子生成：
  - 无噪声无模糊的高分辨率场景真值 G（合成运动员剪影场景）；
  - num_frames 个低分辨率帧：对 G 施加已知亚像素平移 + 微小旋转，
    经轻微运动模糊、整数倍降采样后叠加散粒（泊松）噪声与读出噪声；
  - 每帧相对参考帧的精确变换真值矩阵 M_i = A_ref^{-1} A_i；
  - 无噪声无模糊的高分辨率参考图（参考帧的干净 HR 观测）；
  - 分析师指定的参考帧编号与配准搜索范围参数。

所有随机量均由种子派生的独立子生成器产生，结果完全确定、可复现。
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import convolve

from .transforms import compose, warp_image


def psf_kernel() -> np.ndarray:
    """轻微运动模糊 + 手调对焦偏差的点扩散函数（5x5 高斯，sigma=1.0 HR 像素）。

    同时起到相机光学抗混叠的作用，和为 1。
    """
    r = np.arange(-2, 3, dtype=float)
    g = np.exp(-r * r / 2.0)
    k = np.outer(g, g)
    return k / k.sum()


def _capsule(img, xx, yy, p0, p1, radius, value, softness=0.9):
    """把一条圆角线段（胶囊体）以抗锯齿方式画入 img。"""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    seg_len2 = dx * dx + dy * dy
    if seg_len2 < 1e-9:
        t = np.zeros_like(xx)
    else:
        t = np.clip(((xx - x0) * dx + (yy - y0) * dy) / seg_len2, 0.0, 1.0)
    px = x0 + t * dx
    py = y0 + t * dy
    dist = np.sqrt((xx - px) ** 2 + (yy - py) ** 2)
    edge = 1.0 / (1.0 + np.exp((dist - radius) / softness))
    return img * (1.0 - edge) + value * edge


def _disc(img, xx, yy, center, radius, value, softness=0.9):
    cx, cy = center
    dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    edge = 1.0 / (1.0 + np.exp((dist - radius) / softness))
    return img * (1.0 - edge) + value * edge


def make_scene(size: int, seed: int) -> np.ndarray:
    """生成合成运动员场景（高分辨率真值），强度范围 [0, 1]。"""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:size, 0:size].astype(float)
    s = float(size)

    # 背景：缓变梯度 + 低频纹理 + 随机斑点（提供可配准的纹理）
    img = 0.16 + 0.09 * (xx / s) + 0.04 * np.sin(yy / 9.0) + 0.03 * np.cos(xx / 13.0)
    for _ in range(28):
        cx, cy = rng.uniform(0, s, 2)
        r = rng.uniform(2.5, 9.0)
        amp = rng.uniform(0.03, 0.09) * rng.choice([-1.0, 1.0])
        img += amp * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r * r))

    # 地面
    img += 0.07 * (1.0 / (1.0 + np.exp(-(yy - 0.84 * s) / 1.5)))

    # 运动员（起跳姿态的简笔剪影，深色关节边缘清晰）
    dark = 0.06
    hip = (0.50 * s, 0.52 * s)
    chest = (0.46 * s, 0.34 * s)
    head_c = (0.44 * s, 0.24 * s)
    img = _capsule(img, xx, yy, hip, chest, 0.030 * s, dark)                     # 躯干
    img = _disc(img, xx, yy, head_c, 0.045 * s, dark)                            # 头
    img = _capsule(img, xx, yy, chest, (0.36 * s, 0.22 * s), 0.016 * s, dark)    # 前摆臂
    img = _capsule(img, xx, yy, chest, (0.58 * s, 0.30 * s), 0.016 * s, dark)    # 后摆臂
    img = _capsule(img, xx, yy, hip, (0.60 * s, 0.66 * s), 0.018 * s, dark)      # 摆动大腿
    img = _capsule(img, xx, yy, (0.60 * s, 0.66 * s), (0.66 * s, 0.82 * s),
                   0.015 * s, dark)                                              # 摆动小腿
    img = _capsule(img, xx, yy, hip, (0.44 * s, 0.70 * s), 0.018 * s, dark)      # 支撑大腿
    img = _capsule(img, xx, yy, (0.44 * s, 0.70 * s), (0.42 * s, 0.86 * s),
                   0.015 * s, dark)                                              # 支撑小腿

    # 器械（标枪，细长直线轮廓，用于检验边缘振铃）
    img = _capsule(img, xx, yy, (0.30 * s, 0.18 * s), (0.62 * s, 0.10 * s),
                   0.006 * s, 0.90, softness=0.6)

    return np.clip(img, 0.0, 1.0)


def _frame_transforms(seed: int, num_frames: int, hr_size: int,
                      max_trans_hr: float, max_rot_deg: float):
    """每帧相对场景真值的刚体变换 A_i（由种子确定）。"""
    c = (hr_size - 1) / 2.0
    rng = np.random.default_rng(seed + 1)
    out = []
    for _ in range(num_frames):
        dx, dy = rng.uniform(-max_trans_hr, max_trans_hr, 2)
        theta = rng.uniform(-max_rot_deg, max_rot_deg)
        out.append(compose(float(dx), float(dy), float(theta), c, c))
    return out


def _render_lr(G, A, psf, scale, photons, noise_rng):
    """按变换 A 渲染一个低分辨率帧：warp -> 模糊 -> 降采样 -> 散粒噪声。"""
    hr_size = G.shape[0]
    H = warp_image(G, A, order=3)
    B = convolve(H, psf, mode="nearest")
    lr = B.reshape(hr_size // scale, scale, hr_size // scale, scale).mean(axis=(1, 3))
    noisy = noise_rng.poisson(np.clip(lr, 0.0, None) * photons) / photons
    noisy = noisy + noise_rng.normal(0.0, 0.004, lr.shape)
    return np.clip(noisy, 0.0, 1.0), H


def generate_sequence(seed: int = 7, num_frames: int = 8, ref_frame: int = 4,
                      hr_size: int = 160, scale: int = 2,
                      max_trans_hr: float = 5.0, max_rot_deg: float = 2.0,
                      photons: float = 400.0,
                      search_range: float = 4.0, rot_range: float = 3.0,
                      rot_step: float = 0.25) -> dict:
    """生成完整样本序列与解析真值（确定性）。"""
    G = make_scene(hr_size, seed)
    psf = psf_kernel()
    transforms_abs = _frame_transforms(seed, num_frames, hr_size,
                                       max_trans_hr, max_rot_deg)
    A_ref_inv = np.linalg.inv(transforms_abs[ref_frame])

    lr_frames, hr_clean = [], []
    for i in range(num_frames):
        noise_rng = np.random.default_rng(seed * 100003 + i)
        lr, H = _render_lr(G, transforms_abs[i], psf, scale, photons, noise_rng)
        lr_frames.append(lr)
        hr_clean.append(H)

    # 每帧相对参考帧的精确变换真值：M_i = A_ref^{-1} A_i
    transforms_rel = [A_ref_inv @ A for A in transforms_abs]

    return {
        "seed": seed,
        "num_frames": num_frames,
        "ref_frame": ref_frame,
        "hr_size": hr_size,
        "scale": scale,
        "scene": G,
        "lr_frames": np.stack(lr_frames),
        "hr_clean": np.stack(hr_clean),
        "hr_reference": hr_clean[ref_frame],  # 无噪声无模糊的高分辨率参考图
        "transforms_true": np.stack(transforms_rel),  # 帧 i -> 参考帧坐标 (HR)
        "transforms_abs": np.stack(transforms_abs),   # 帧 i -> 场景真值坐标 (HR)
        "psf": psf,
        "params": {
            "search_range": float(search_range),
            "rot_range": float(rot_range),
            "rot_step": float(rot_step),
            "photons": float(photons),
            "max_trans_hr": float(max_trans_hr),
            "max_rot_deg": float(max_rot_deg),
        },
    }


def replacement_frame(seed: int, frame_idx: int, hr_size: int, scale: int,
                      max_trans_hr: float, max_rot_deg: float,
                      photons: float, replace_seed: int | None = None) -> dict:
    """生成用于替换的新帧（不同噪声实现与不同的随机变换），确定性。"""
    if replace_seed is None:
        replace_seed = seed + 7919 * (frame_idx + 1)
    G = make_scene(hr_size, seed)  # 同一场景真值
    psf = psf_kernel()
    c = (hr_size - 1) / 2.0
    rng = np.random.default_rng(replace_seed + 1)
    dx, dy = rng.uniform(-max_trans_hr, max_trans_hr, 2)
    theta = rng.uniform(-max_rot_deg, max_rot_deg)
    A_new = compose(float(dx), float(dy), float(theta), c, c)
    noise_rng = np.random.default_rng(replace_seed * 100003 + frame_idx)
    lr, H = _render_lr(G, A_new, psf, scale, photons, noise_rng)
    return {"lr": lr, "hr_clean": H, "A_new": A_new, "replace_seed": replace_seed}
