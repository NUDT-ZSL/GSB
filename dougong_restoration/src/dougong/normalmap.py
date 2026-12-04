"""解析雕花高度场与切线空间法线贴图。

约定（与 ``tangent.py`` 输出的逐三角形基一致）:
    贴图 R 通道 = 切线 T（UV.u 增大方向）上的法线分量;
    贴图 G 通道 = 副法线 B（UV.v 增大方向）上的分量;
    贴图 B 通道 = 平滑法线 N 分量。
高度场 H(u,v) 沿构件基准法线方向抬升，切线空间法线取
``normalize(-dH/ds_T, -dH/ds_B, 1)``，其中 ``s_T/s_B`` 为切线方向物理长度。
"""
from __future__ import annotations

import numpy as np


def envelope(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """光滑边界包络 sin^2(pi u) sin^2(pi v) 及其解析偏导。"""
    eu = np.sin(np.pi * u) ** 2
    ev = np.sin(np.pi * v) ** 2
    env = eu * ev
    env_u = np.pi * np.sin(2.0 * np.pi * u) * ev
    env_v = eu * np.pi * np.sin(2.0 * np.pi * v)
    return env, env_u, env_v


def panel_pattern(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """雕花板主纹：缠枝正弦波 + 八瓣莲花 + 中心莲蕊，返回 (pattern, d/du, d/dv)。"""
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)

    a = 2.0 * np.pi * (3.0 * u + 0.35 * np.sin(2.0 * np.pi * v))
    ca = np.cos(a)
    wave_a = 0.55 * np.sin(a)
    wave_a_u = 0.55 * ca * (6.0 * np.pi)
    da_dv = 2.0 * np.pi * 0.35 * 2.0 * np.pi * np.cos(2.0 * np.pi * v)
    wave_a_v = 0.55 * ca * da_dv

    b = 2.0 * np.pi * (5.0 * v + 0.25 * np.sin(2.0 * np.pi * u))
    cb = np.cos(b)
    wave_b = 0.30 * np.sin(b)
    db_du = 2.0 * np.pi * 0.25 * 2.0 * np.pi * np.cos(2.0 * np.pi * u)
    wave_b_u = 0.30 * cb * db_du
    wave_b_v = 0.30 * cb * (10.0 * np.pi)

    p = wave_a + wave_b
    pu = wave_a_u + wave_b_u
    pv = wave_a_v + wave_b_v

    cu0, cv0 = 0.5, 0.52
    for k in range(8):
        phi = 2.0 * np.pi * k / 8.0
        cu = cu0 + 0.17 * np.cos(phi)
        cv = cv0 + 0.13 * np.sin(phi)
        su, sv = 0.052, 0.042
        du = u - cu
        dv = v - cv
        g = np.exp(-((du / su) ** 2 + (dv / sv) ** 2))
        p = p + 0.55 * g
        pu = pu + 0.55 * g * (-2.0 * du / (su * su))
        pv = pv + 0.55 * g * (-2.0 * dv / (sv * sv))

    g = np.exp(-(((u - cu0) / 0.045) ** 2 + ((v - cv0) / 0.038) ** 2))
    p = p + 0.65 * g
    pu = pu + 0.65 * g * (-2.0 * (u - cu0) / 0.045 ** 2)
    pv = pv + 0.65 * g * (-2.0 * (v - cv0) / 0.038 ** 2)
    return p, pu, pv


def frieze_pattern(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """挂落卷草纹（较密、较浅），返回 (pattern, d/du, d/dv)。"""
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)

    a = 2.0 * np.pi * (4.0 * u + 0.30 * np.sin(3.0 * np.pi * v))
    ca = np.cos(a)
    p = 0.60 * np.sin(a)
    pu = 0.60 * ca * (8.0 * np.pi)
    da_dv = 2.0 * np.pi * 0.30 * 3.0 * np.pi * np.cos(3.0 * np.pi * v)
    pv = 0.60 * ca * da_dv

    b = 2.0 * np.pi * 6.0 * v
    cb = np.cos(b)
    p = p + 0.35 * np.sin(b)
    pv = pv + 0.35 * cb * (12.0 * np.pi)

    for k in range(6):
        phi = 2.0 * np.pi * k / 6.0 + 0.3
        cu = 0.5 + 0.22 * np.cos(phi)
        cv = 0.5 + 0.28 * np.sin(phi)
        su, sv = 0.060, 0.10
        du = u - cu
        dv = v - cv
        g = np.exp(-((du / su) ** 2 + (dv / sv) ** 2))
        p = p + 0.45 * g
        pu = pu + 0.45 * g * (-2.0 * du / (su * su))
        pv = pv + 0.45 * g * (-2.0 * dv / (sv * sv))
    return p, pu, pv


def wood_grain_pattern(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """结构构件的细腻木纹高度场（低幅度），返回 (h, hu, hv) 量级的场与导。"""
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    a = 2.0 * np.pi * (16.0 * u + 0.9 * np.sin(2.0 * np.pi * 3.0 * v))
    ca = np.cos(a)
    p = 0.5 * np.sin(a) + 0.25 * np.sin(2.0 * np.pi * 31.0 * u + 2.0 * v)
    pu = 0.5 * ca * (32.0 * np.pi) + 0.25 * np.cos(2.0 * np.pi * 31.0 * u + 2.0 * v) * (62.0 * np.pi)
    da_dv = 2.0 * np.pi * 0.9 * 6.0 * np.pi * np.cos(6.0 * np.pi * v)
    pv = 0.5 * ca * da_dv + 0.5 * np.cos(2.0 * np.pi * 31.0 * u + 2.0 * v)
    return p, pu, pv


# ---------------------------------------------------------------------------
# 雕花板边框卷草（接缝边带的强起伏纹样，解析导数）
# ---------------------------------------------------------------------------
BORDER_AMPLITUDE = 0.016
BORDER_BAND = 0.17


def _border_band(v: np.ndarray, top: bool) -> tuple[np.ndarray, np.ndarray]:
    """接缝附近边框包络 sin^2(pi*x) 及其对 v 的导数；边界处函数与导数均为 0。"""
    if top:
        x = np.clip((1.0 - v) / BORDER_BAND, 0.0, 1.0)
        e = np.sin(np.pi * x) ** 2
        e_v = -(np.pi / BORDER_BAND) * np.sin(2.0 * np.pi * x)
    else:
        x = np.clip(v / BORDER_BAND, 0.0, 1.0)
        e = np.sin(np.pi * x) ** 2
        e_v = (np.pi / BORDER_BAND) * np.sin(2.0 * np.pi * x)
    return e, e_v


def panel_border_relief(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """上下两条接缝边框的卷草浮雕，返回 (H, H_u, H_v)（米）。"""
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    h = np.zeros_like(u)
    hu = np.zeros_like(u)
    hv = np.zeros_like(u)

    e_b, ev_b = _border_band(v, top=False)
    a_b = 2.0 * np.pi * 9.0 * u + 0.35 * np.sin(2.0 * np.pi * 2.0 * u)
    s_b = np.sin(a_b)
    s_b_u = np.cos(a_b) * (18.0 * np.pi + 0.35 * 4.0 * np.pi
                           * np.cos(4.0 * np.pi * u))
    h = h + BORDER_AMPLITUDE * e_b * s_b
    hu = hu + BORDER_AMPLITUDE * e_b * s_b_u
    hv = hv + BORDER_AMPLITUDE * ev_b * s_b

    e_t, ev_t = _border_band(v, top=True)
    a_t = 2.0 * np.pi * 10.0 * u + 0.30 * np.sin(2.0 * np.pi * 3.0 * u)
    s_t = np.sin(a_t)
    s_t_u = np.cos(a_t) * (20.0 * np.pi + 0.30 * 6.0 * np.pi
                           * np.cos(6.0 * np.pi * u))
    h = h + BORDER_AMPLITUDE * e_t * s_t
    hu = hu + BORDER_AMPLITUDE * e_t * s_t_u
    hv = hv + BORDER_AMPLITUDE * ev_t * s_t
    return h, hu, hv


def panel_full_relief(u: np.ndarray, v: np.ndarray,
                      main_amplitude: float = 0.010) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """雕花板完整解析浮雕 = 中央主纹（带光滑包络）+ 上下接缝边框卷草。"""
    env, env_u, env_v = envelope(u, v)
    pat, pat_u, pat_v = panel_pattern(u, v)
    h_main = main_amplitude * env * pat
    hu_main = main_amplitude * (env_u * pat + env * pat_u)
    hv_main = main_amplitude * (env_v * pat + env * pat_v)
    h_b, hu_b, hv_b = panel_border_relief(u, v)
    return h_main + h_b, hu_main + hu_b, hv_main + hv_b


def relief_normal_map_field(field_fn, width: int, height: int,
                            physical_w: float, physical_h: float,
                            strength: float = 1.0,
                            channel_defect: str = "") -> np.ndarray:
    """直接由解析高度导数场 field_fn(u,v)->(H,Hu,Hv) 生成切线空间法线贴图。"""
    us = (np.arange(width) + 0.5) / width
    vs = (np.arange(height) + 0.5) / height
    uu, vv = np.meshgrid(us, vs)
    _, h_u, h_v = field_fn(uu, vv)
    slope_t = strength * h_u / max(physical_w, 1e-9)
    slope_b = strength * h_v / max(physical_h, 1e-9)
    nmap = np.stack([-slope_t, -slope_b, np.ones_like(slope_t)], axis=-1)
    nmap = nmap / np.linalg.norm(nmap, axis=-1, keepdims=True)
    if channel_defect == "flip_y":
        nmap[..., 1] *= -1.0
        nmap = nmap / np.linalg.norm(nmap, axis=-1, keepdims=True)
    elif channel_defect == "flip_x":
        nmap[..., 0] *= -1.0
        nmap = nmap / np.linalg.norm(nmap, axis=-1, keepdims=True)
    return nmap.astype(np.float64)


def relief_normal_map(pattern_fn, width: int, height: int,
                      physical_w: float, physical_h: float,
                      amplitude: float, strength: float = 1.0,
                      channel_defect: str = "") -> np.ndarray:
    """由解析高度场生成切线空间法线贴图 float 数组 (H,W,3)。

    physical_w/h: UV 全域 [0,1]^2 对应的构件物理尺寸（米），用于把
    对归一化 UV 的导数换算为沿切线的物理斜率。
    channel_defect: 生成后植入贴图缺陷，``flip_y`` 表示 G 通道（V 向）
    被错误取反，模拟贴图重新导出时的朝向错误。
    """
    us = (np.arange(width) + 0.5) / width
    vs = (np.arange(height) + 0.5) / height
    uu, vv = np.meshgrid(us, vs)  # shape (height, width)
    env, env_u, env_v = envelope(uu, vv)
    pat, pat_u, pat_v = pattern_fn(uu, vv)
    h_u = amplitude * (env_u * pat + env * pat_u)
    h_v = amplitude * (env_v * pat + env * pat_v)
    slope_t = strength * h_u / max(physical_w, 1e-9)
    slope_b = strength * h_v / max(physical_h, 1e-9)
    nmap = np.stack([-slope_t, -slope_b, np.ones_like(slope_t)], axis=-1)
    nmap = nmap / np.linalg.norm(nmap, axis=-1, keepdims=True)
    if channel_defect == "flip_y":
        nmap[..., 1] *= -1.0
        nmap = nmap / np.linalg.norm(nmap, axis=-1, keepdims=True)
    elif channel_defect == "flip_x":
        nmap[..., 0] *= -1.0
        nmap = nmap / np.linalg.norm(nmap, axis=-1, keepdims=True)
    return nmap.astype(np.float64)


def sample_normal_map(nmap: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """双线性采样法线贴图，UV 按 repeat 包裹；uv 形状 (...,2)，返回 (...,3)。"""
    h, w, _ = nmap.shape
    u = np.mod(uv[..., 0], 1.0) * w - 0.5
    v = np.mod(uv[..., 1], 1.0) * h - 0.5
    x0 = np.floor(u).astype(np.int64)
    y0 = np.floor(v).astype(np.int64)
    fx = u - x0
    fy = v - y0
    x1 = x0 + 1
    y1 = y0 + 1
    x0c = np.clip(x0, 0, w - 1)
    x1c = np.clip(x1, 0, w - 1)
    y0c = np.clip(y0, 0, h - 1)
    y1c = np.clip(y1, 0, h - 1)
    # repeat 包裹（对越界索引取模）
    x0w = np.mod(x0, w)
    x1w = np.mod(x1, w)
    y0w = np.mod(y0, h)
    y1w = np.mod(y1, h)
    c00 = nmap[y0w, x0w]
    c10 = nmap[y0w, x1w]
    c01 = nmap[y1w, x0w]
    c11 = nmap[y1w, x1w]
    fx3 = fx[..., None]
    fy3 = fy[..., None]
    top = c00 * (1 - fx3) + c10 * fx3
    bot = c01 * (1 - fx3) + c11 * fx3
    sampled = top * (1 - fy3) + bot * fy3
    return sampled / np.maximum(np.linalg.norm(sampled, axis=-1, keepdims=True), 1e-12)


def transform_tangent_normal(n_ts: np.ndarray, T: np.ndarray,
                             B: np.ndarray, N: np.ndarray) -> np.ndarray:
    """用逐三角形正交基把切线空间法线变换到世界空间。

    n_ts 形状 (...,3)；T/B/N 形状 (3,) 或可广播。
    """
    n_w = (n_ts[..., 0:1] * T + n_ts[..., 1:2] * B
           + n_ts[..., 2:3] * N)
    return n_w / np.maximum(np.linalg.norm(n_w, axis=-1, keepdims=True), 1e-12)


def angle_between_deg(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """逐向量夹角（度），支持广播，输入会被单位化。"""
    a = a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-12)
    b = b / np.maximum(np.linalg.norm(b, axis=-1, keepdims=True), 1e-12)
    cos = np.clip(np.sum(a * b, axis=-1), -1.0, 1.0)
    return np.degrees(np.arccos(cos))
