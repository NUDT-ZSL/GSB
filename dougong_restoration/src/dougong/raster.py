"""纯 NumPy 软件光栅化器：针孔相机 + 三角形扫描转换 + 透视校正属性插值。

不依赖 OpenGL/Pillow；输出逐像素的着色结果、变换法线-平滑法线夹角图、
异常掩膜与像素所属全局三角形编号（供“异常位置与清单一致”的验收核对）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import config
from .normalmap import angle_between_deg, sample_normal_map, transform_tangent_normal

NEAR_PLANE = 0.05


@dataclass
class CameraFrame:
    name: str
    W: int
    H: int
    eye: np.ndarray
    fwd: np.ndarray
    right: np.ndarray
    up_c: np.ndarray
    fpx: float


def make_frame(cam) -> CameraFrame:
    eye = np.asarray(cam.position, dtype=np.float64)
    target = np.asarray(cam.target, dtype=np.float64)
    world_up = np.asarray(cam.up, dtype=np.float64)
    fwd = target - eye
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, world_up)
    if np.linalg.norm(right) < 1e-9:
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    up_c = np.cross(right, fwd)
    up_c /= np.linalg.norm(up_c)
    fpx = (cam.height * 0.5) / np.tan(np.radians(cam.fov_deg) * 0.5)
    return CameraFrame(name=cam.name, W=int(cam.width), H=int(cam.height),
                       eye=eye, fwd=fwd, right=right, up_c=up_c, fpx=fpx)


def project_points(frame: CameraFrame, P: np.ndarray):
    """把世界点 (N,3) 投影到屏幕，返回 sx, sy, zc（相机前向深度）。"""
    P = np.asarray(P, dtype=np.float64)
    rel = P - frame.eye
    xc = rel @ frame.right
    yc = rel @ frame.up_c
    zc = rel @ frame.fwd
    safe_z = np.maximum(zc, 1e-6)
    sx = frame.W * 0.5 + frame.fpx * xc / safe_z
    sy = frame.H * 0.5 - frame.fpx * yc / safe_z
    return sx, sy, zc


def _interp_persp(w0, w1, w2, z0, z1, z2, a0, a1, a2):
    """透视校正插值：权重为屏幕重心坐标，z 为相机空间深度。"""
    inv_z = np.asarray([1.0 / z0, 1.0 / z1, 1.0 / z2], dtype=np.float64)
    w = np.stack([w0, w1, w2], axis=0)          # (3, H, W)
    a = np.stack([np.asarray(a0), np.asarray(a1), np.asarray(a2)], axis=0)
    wzi = w * inv_z[:, None, None]
    denom = np.sum(wzi, axis=0)
    if a.ndim == 1:                             # 标量属性
        num = np.sum(wzi * a[:, None], axis=0)
        return num / np.maximum(denom, 1e-12)
    num = np.einsum("ihw,id,i->hwd", wzi, a, np.ones(3))
    return num / np.maximum(denom[..., None], 1e-12)


def render_scene(scene, cam, smooth_by_comp: dict, bases_by_comp: dict,
                 anomaly_thresh: float = config.ANOMALY_ANGLE_THRESHOLD_DEG,
                 light_dir=config.LIGHT_DIR, fill_dir=config.FILL_LIGHT_DIR,
                 background=(0.105, 0.115, 0.135)) -> dict:
    """渲染一个相机视角。返回图像/诊断缓冲与帧信息。"""
    frame = make_frame(cam)
    W, H = frame.W, frame.H
    Vg, Fg, UVg, vcomp, fcomp = scene.global_mesh()

    n_smooth_g = np.vstack([smooth_by_comp[c.cid][0] for c in scene.components])
    Tg = np.vstack([bases_by_comp[c.cid].T for c in scene.components])
    Bg = np.vstack([bases_by_comp[c.cid].B for c in scene.components])
    Ntg = np.vstack([bases_by_comp[c.cid].Ntri for c in scene.components])

    light = np.asarray(light_dir, dtype=np.float64)
    light /= np.linalg.norm(light)
    fill = np.asarray(fill_dir, dtype=np.float64)
    fill /= np.linalg.norm(fill)

    depth_buf = np.full((H, W), np.inf, dtype=np.float64)
    rgb_buf = np.tile(np.asarray(background, dtype=np.float64), (H, W, 1))
    angle_buf = np.full((H, W), -1.0, dtype=np.float32)
    anom_buf = np.zeros((H, W), dtype=bool)
    tri_buf = np.full((H, W), -1, dtype=np.int32)
    covered = np.zeros((H, W), dtype=bool)
    skipped_behind = 0

    yy, xx = np.mgrid[0:H, 0:W]

    for ti in range(len(Fg)):
        ci = int(fcomp[ti])
        comp = scene.components[ci]
        if comp.normal_map is None:
            continue
        ids = Fg[ti]
        P = Vg[ids]
        UV = UVg[ids]
        Nv = n_smooth_g[ids]

        rel = P - frame.eye
        xc = rel @ frame.right
        yc = rel @ frame.up_c
        zc = rel @ frame.fwd
        if np.any(zc <= NEAR_PLANE):
            skipped_behind += 1
            continue

        sx = W * 0.5 + frame.fpx * xc / zc
        sy = H * 0.5 - frame.fpx * yc / zc

        x0 = max(int(np.floor(sx.min())), 0)
        x1 = min(int(np.ceil(sx.max())), W - 1)
        y0 = max(int(np.floor(sy.min())), 0)
        y1 = min(int(np.ceil(sy.max())), H - 1)
        if x1 < x0 or y1 < y0:
            continue

        px = (np.arange(x0, x1 + 1) + 0.5)[None, :]
        py = (np.arange(y0, y1 + 1) + 0.5)[:, None]
        den = ((sy[1] - sy[2]) * (sx[0] - sx[2])
               - (sx[1] - sx[2]) * (sy[0] - sy[2]))
        if abs(den) < 1e-12:
            continue
        w0 = ((sy[1] - sy[2]) * (px - sx[2])
              + (sx[2] - sx[1]) * (py - sy[2])) / den
        w1 = ((sy[2] - sy[0]) * (px - sx[2])
              + (sx[0] - sx[2]) * (py - sy[2])) / den
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-5) & (w1 >= -1e-5) & (w2 >= -1e-5)
        if not np.any(inside):
            continue

        z_pix = 1.0 / np.maximum(
            w0 / zc[0] + w1 / zc[1] + w2 / zc[2], 1e-12)
        bbox_depth = depth_buf[y0:y1 + 1, x0:x1 + 1]
        win = inside & (z_pix < bbox_depth)
        if not np.any(win):
            continue

        uv_pix = _interp_persp(w0, w1, w2, zc[0], zc[1], zc[2],
                               UV[0], UV[1], UV[2])
        nsmooth_pix = _interp_persp(w0, w1, w2, zc[0], zc[1], zc[2],
                                    Nv[0], Nv[1], Nv[2])
        nsmooth_pix /= np.maximum(np.linalg.norm(nsmooth_pix, axis=-1, keepdims=True), 1e-12)
        p_pix = _interp_persp(w0, w1, w2, zc[0], zc[1], zc[2],
                              P[0], P[1], P[2])

        nts = sample_normal_map(comp.normal_map, uv_pix)
        nw = transform_tangent_normal(nts, Tg[ti], Bg[ti], Ntg[ti])
        ang = angle_between_deg(nw, nsmooth_pix)
        anom = ang > anomaly_thresh

        view = frame.eye[None, None, :] - p_pix
        view /= np.maximum(np.linalg.norm(view, axis=-1, keepdims=True), 1e-12)
        facing = np.sum(nw * view, axis=-1)
        nsh = np.where((facing < 0)[..., None], -nw, nw)

        d1 = np.clip(np.sum(nsh * light, axis=-1), 0.0, 1.0)
        d2 = np.clip(np.sum(nsh * fill, axis=-1), 0.0, 1.0)
        half_v = light[None, None, :] + view
        half_v /= np.maximum(np.linalg.norm(half_v, axis=-1, keepdims=True), 1e-12)
        spec = np.power(np.clip(np.sum(nsh * half_v, axis=-1), 0.0, 1.0), 26) * 0.16

        grain = 0.94 + 0.06 * np.sin(
            22.0 * p_pix[..., 0] + 13.0 * p_pix[..., 2]
            + 2.5 * np.sin(9.0 * p_pix[..., 1]))
        albedo = comp.albedo[None, None, :] * grain[..., None]
        lit = albedo * (0.42 + 0.82 * d1[..., None] + 0.30 * d2[..., None])
        lit = lit + spec[..., None]
        srgb = np.clip(lit, 0.0, 1.0) ** (1.0 / 2.2)

        sl = (slice(y0, y1 + 1), slice(x0, x1 + 1))
        rgb_buf[sl][win] = srgb[win]
        angle_buf[sl][win] = ang[win].astype(np.float32)
        anom_buf[sl][win] = anom[win]
        tri_buf[sl][win] = ti
        covered[sl][win] = True
        depth_buf[sl][win] = z_pix[win]

    return {
        "frame": frame, "rgb_srgb": np.clip(rgb_buf, 0, 1),
        "angle_map": angle_buf, "anomaly_mask": anom_buf,
        "tri_map": tri_buf, "covered": covered,
        "skipped_behind": skipped_behind,
        "n_pixels_covered": int(covered.sum()),
        "n_anomaly_pixels": int(anom_buf.sum()),
    }
