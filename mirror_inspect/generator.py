"""确定性镜面测量生成器。

按固定种子产出：
  - 解析面形函数（低频球差项 + 中频正弦环带 + 随机高频正弦噪声叠加）
  - 采样网格（名义抛物面 + 面形误差）
  - 视场光线束参数
  - 解析真值：逐光线光程差、泽尼克系数理论值、斯特列尔比理论值

同一种子与参数重复生成，网格文件与真值文件逐字节一致。
"""
from __future__ import annotations

import json

import numpy as np

from .config import OpticalConfig

N_NOISE = 8  # 高频噪声正弦分量数


# ---------------------------------------------------------------- 解析面形

def surface_params(seed: int) -> dict:
    """由种子确定性地生成解析面形参数。"""
    rs = np.random.RandomState(seed)
    p = {
        "a_sph": 3e-8 * (0.8 + 0.4 * rs.rand()),          # 低频球差项幅值 (m)
        "a_def": 2e-8 * (0.8 + 0.4 * rs.rand()),          # 低频离焦项幅值 (m)
        "ring_amp": 1.5e-8 * (0.8 + 0.4 * rs.rand()),     # 中频环带幅值 (m)
        "ring_freq": 6.0,                                  # 环带数（半径方向）
        "ring_phase": float(2 * np.pi * rs.rand()),
        "ring_center": 0.55,
        "ring_width": 0.30,
        "noise_u": rs.uniform(8.0, 24.0, N_NOISE),         # 高频噪声空间频率 (cycles/口径)
        "noise_v": rs.uniform(8.0, 24.0, N_NOISE),
        "noise_c": 3e-9 * (0.5 + rs.rand(N_NOISE)),        # 噪声幅值 (m)
        "noise_phi": rs.uniform(0.0, 2 * np.pi, N_NOISE),
    }
    return p


def surface_error(x, y, p, radius):
    """解析面形误差 z_e(x, y)（不含名义抛物面）。"""
    rho = np.hypot(x, y) / radius
    z = p["a_sph"] * rho ** 4 + p["a_def"] * rho ** 2
    env = np.exp(-((rho - p["ring_center"]) / p["ring_width"]) ** 2)
    z = z + p["ring_amp"] * np.sin(2 * np.pi * p["ring_freq"] * rho + p["ring_phase"]) * env
    for i in range(N_NOISE):
        z = z + p["noise_c"][i] * np.sin(
            2 * np.pi * (p["noise_u"][i] * x + p["noise_v"][i] * y) / (2 * radius)
            + p["noise_phi"][i])
    return z


def surface_error_grad(x, y, p, radius):
    """解析面形误差梯度 (dz/dx, dz/dy)。"""
    rho = np.hypot(x, y) / radius
    r = np.maximum(np.hypot(x, y), 1e-30)
    drho_dx = x / (r * radius)
    drho_dy = y / (r * radius)

    dlow = 4 * p["a_sph"] * rho ** 3 + 2 * p["a_def"] * rho
    env = np.exp(-((rho - p["ring_center"]) / p["ring_width"]) ** 2)
    arg = 2 * np.pi * p["ring_freq"] * rho + p["ring_phase"]
    dring = p["ring_amp"] * (
        2 * np.pi * p["ring_freq"] * np.cos(arg) * env
        + np.sin(arg) * env * (-2 * (rho - p["ring_center"]) / p["ring_width"] ** 2))
    d = (dlow + dring)
    gx = d * drho_dx
    gy = d * drho_dy
    for i in range(N_NOISE):
        kx = 2 * np.pi * p["noise_u"][i] / (2 * radius)
        ky = 2 * np.pi * p["noise_v"][i] / (2 * radius)
        argn = kx * x + ky * y + p["noise_phi"][i]
        gx = gx + p["noise_c"][i] * kx * np.cos(argn)
        gy = gy + p["noise_c"][i] * ky * np.cos(argn)
    return gx, gy


def nominal_z(x, y, focal_length):
    return (x ** 2 + y ** 2) / (4.0 * focal_length)


def analytic_surface(x, y, p, cfg: OpticalConfig):
    return nominal_z(x, y, cfg.focal_length) + surface_error(x, y, p, cfg.radius)


def analytic_surface_grad(x, y, p, cfg: OpticalConfig):
    gx, gy = surface_error_grad(x, y, p, cfg.radius)
    return gx + x / (2 * cfg.focal_length), gy + y / (2 * cfg.focal_length)


# ---------------------------------------------------------------- 光线束

def _sample_pupil(cfg: OpticalConfig, field_idx: int):
    """按抖动策略在入瞳内采样光线起点 (x, y)。"""
    n = cfg.rays_per_field
    k = int(np.ceil(np.sqrt(n)))
    r_max = cfg.radius * 0.98
    xs, ys = [], []
    rs = np.random.RandomState(cfg.seed * 100003 + field_idx)
    for i in range(k):
        for j in range(k):
            cx = -r_max + (2 * r_max) * (i + 0.5) / k
            cy = -r_max + (2 * r_max) * (j + 0.5) / k
            if cfg.jitter == "uniform":
                cx += (rs.rand() - 0.5) * 2 * r_max / k
                cy += (rs.rand() - 0.5) * 2 * r_max / k
            elif cfg.jitter == "stratified":
                cx += (rs.rand() - 0.5) * r_max / k
                cy += (rs.rand() - 0.5) * r_max / k
            if cx * cx + cy * cy <= r_max ** 2:
                xs.append(cx)
                ys.append(cy)
    return np.array(xs), np.array(ys)


def generate_rays(cfg: OpticalConfig):
    """生成全部视场的光线起点与方向。返回 dict 列表。"""
    rays = []
    rid = 0
    for fi, theta in enumerate(cfg.field_angles):
        d = np.array([np.sin(theta), 0.0, -np.cos(theta)])
        xs, ys = _sample_pupil(cfg, fi)
        for x, y in zip(xs, ys):
            rays.append({
                "ray_id": rid,
                "field": fi,
                "origin": np.array([x, y, cfg.entrance_z]),
                "direction": d.copy(),
            })
            rid += 1
    return rays


# ---------------------------------------------------------------- 解析真值（独立参考实现）

def _analytic_intersect(origin, direction, p, cfg):
    """对解析曲面做牛顿迭代求交（高精度参考）。"""
    t = (nominal_z(origin[..., 0], origin[..., 1], cfg.focal_length)
         - origin[..., 2]) / direction[..., 2]
    for _ in range(100):
        px = origin[..., 0] + t * direction[..., 0]
        py = origin[..., 1] + t * direction[..., 1]
        pz = origin[..., 2] + t * direction[..., 2]
        g = pz - analytic_surface(px, py, p, cfg)
        gx, gy = analytic_surface_grad(px, py, p, cfg)
        dg = direction[..., 2] - gx * direction[..., 0] - gy * direction[..., 1]
        t = t - g / dg
    return t


def _reflect_analytic(hx, hy, hz, directions, p, cfg):
    gx, gy = analytic_surface_grad(hx, hy, p, cfg)
    n = np.stack([-gx, -gy, np.ones_like(gx)], axis=-1)
    n = n / np.linalg.norm(n, axis=-1, keepdims=True)
    d = directions
    return d - 2 * np.sum(d * n, axis=-1, keepdims=True) * n


def reference_sphere(theta, cfg):
    """参考球：球心 = 理想高斯像点 (f*tan(theta), 0, f)，球面过镜面顶点。"""
    f = cfg.focal_length
    center = np.array([f * np.tan(theta), 0.0, f])
    return center, f / np.cos(theta)


def _sphere_t(points, d2, center, radius):
    """光线到参考球的近交点距离。"""
    q = points - center
    b = np.sum(q * d2, axis=-1)
    disc = b ** 2 - (np.sum(q * q, axis=-1) - radius ** 2)
    disc = np.maximum(disc, 0.0)
    return -b - np.sqrt(disc)


def analytic_chief(theta, p, cfg):
    """主光线解析追迹：返回 (交点, 反射方向, 参考球心, 半径, 主光线OPL)。"""
    d = np.array([np.sin(theta), 0.0, -np.cos(theta)])
    o = np.array([0.0, 0.0, cfg.entrance_z])
    t1 = float(_analytic_intersect(o[None], d[None], p, cfg)[0])
    hit = o + t1 * d
    d2 = _reflect_analytic(hit[0], hit[1], hit[2], d[None], p, cfg)[0]
    center, radius = reference_sphere(theta, cfg)
    t_s = float(_sphere_t(hit[None], d2[None], center, radius)[0])
    return hit, d2, center, radius, t1 + t_s


def analytic_opd(origins, directions, chief_origin, chief_direction,
                 center, radius, p, cfg):
    """解析光程：入瞳参考面 -> 镜面 -> 参考球面，返回 (OPL, 像面交点)。"""
    t1 = _analytic_intersect(origins, directions, p, cfg)
    hx = origins[..., 0] + t1 * directions[..., 0]
    hy = origins[..., 1] + t1 * directions[..., 1]
    hz = origins[..., 2] + t1 * directions[..., 2]
    d2 = _reflect_analytic(hx, hy, hz, directions, p, cfg)
    hits = np.stack([hx, hy, hz], axis=-1)
    t_s = _sphere_t(hits, d2, center, radius)
    t2 = (cfg.focal_length - hz) / d2[..., 2]
    ix = hx + t2 * d2[..., 0]
    iy = hy + t2 * d2[..., 1]
    # 入瞳处相对主光线的波前程差修正
    pre = np.sum((origins - chief_origin) * chief_direction, axis=-1)
    opl = pre + t1 + t_s
    return opl, np.stack([ix, iy], axis=-1)


def generate_truth(cfg: OpticalConfig, rays=None):
    """生成解析真值：逐光线 OPD、泽尼克理论系数、斯特列尔比理论值。"""
    from .zernike import zernike_projection, piston_tilt_removed_std, TERMS

    p = surface_params(cfg.seed)
    if rays is None:
        rays = generate_rays(cfg)

    truth_rays = []
    for fi in range(len(cfg.field_angles)):
        field_rays = [r for r in rays if r["field"] == fi]
        origins = np.array([r["origin"] for r in field_rays])
        dirs = np.array([r["direction"] for r in field_rays])
        chief_o = np.array([0.0, 0.0, cfg.entrance_z])
        chief_d = dirs[0]
        _, _, center, radius, chief_opl = analytic_chief(
            cfg.field_angles[fi], p, cfg)
        opl, _ = analytic_opd(origins, dirs, chief_o, chief_d,
                              center, radius, p, cfg)
        opd = opl - chief_opl
        for r, v in zip(field_rays, opd):
            truth_rays.append({"ray_id": r["ray_id"], "field": fi,
                               "opd_truth": float(v)})

    # 泽尼克理论值：对视场 0 的解析波前在密采样入瞳上投影
    n_dense = 257
    g = np.linspace(-1, 1, n_dense)
    gx, gy = np.meshgrid(g, g)
    mask = gx ** 2 + gy ** 2 <= 0.98 ** 2
    px, py = gx[mask] * cfg.radius, gy[mask] * cfg.radius
    origins = np.stack([px, py, np.full_like(px, cfg.entrance_z)], axis=-1)
    theta = cfg.field_angles[0]
    d = np.array([np.sin(theta), 0.0, -np.cos(theta)])
    dirs = np.broadcast_to(d, origins.shape)
    chief_o = np.array([0.0, 0.0, cfg.entrance_z])
    _, _, center, radius, chief_opl = analytic_chief(theta, p, cfg)
    opl, _ = analytic_opd(origins, dirs, chief_o, d, center, radius, p, cfg)
    w = opl - chief_opl
    xn, yn = gx[mask] / 0.98, gy[mask] / 0.98
    coeffs = zernike_projection(xn, yn, w, cfg.zernike_terms)
    sigma = piston_tilt_removed_std(xn, yn, w)
    strehl = float(np.exp(-((2 * np.pi * sigma / cfg.wavelength) ** 2)))

    return {
        "rays": truth_rays,
        "zernike_theory": [
            {"term": TERMS[j][0], "index": j + 1, "coeff": float(coeffs[j])}
            for j in range(cfg.zernike_terms)
        ],
        "sigma_theory": sigma,
        "strehl_theory": strehl,
    }


# ---------------------------------------------------------------- 网格与文件产出

def generate_grid(cfg: OpticalConfig):
    """生成面形误差网格（不含名义抛物面，名义形由几何模型解析叠加）。"""
    p = surface_params(cfg.seed)
    g = np.linspace(-cfg.radius, cfg.radius, cfg.grid_size)
    gx, gy = np.meshgrid(g, g)
    return surface_error(gx, gy, p, cfg.radius).astype(np.float64)


def generate_dataset(cfg: OpticalConfig, out_dir):
    """完整产出：网格文件 + 真值文件 + 配置快照。返回路径 dict。"""
    import os
    os.makedirs(out_dir, exist_ok=True)
    grid = generate_grid(cfg)
    rays = generate_rays(cfg)
    truth = generate_truth(cfg, rays)

    grid_path = os.path.join(out_dir, "mirror_grid.npy")
    np.save(grid_path, grid)

    truth_doc = {
        "mirror_id": cfg.mirror_id,
        "seed": cfg.seed,
        "config": cfg.snapshot(),
        "rays": [
            {
                "ray_id": r["ray_id"],
                "field": r["field"],
                "origin": [float(v) for v in r["origin"]],
                "direction": [float(v) for v in r["direction"]],
            }
            for r in rays
        ],
        "truth": truth,
    }
    truth_path = os.path.join(out_dir, "truth.json")
    with open(truth_path, "w", encoding="utf-8") as fh:
        json.dump(truth_doc, fh, sort_keys=True, indent=1)

    cfg_path = os.path.join(out_dir, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg.snapshot(), fh, sort_keys=True, indent=1)

    return {"grid": grid_path, "truth": truth_path, "config": cfg_path}
