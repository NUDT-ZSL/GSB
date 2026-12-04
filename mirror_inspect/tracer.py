"""反射光线追迹与光程差积分。

每条光线独立处理：单条异常（E_GEOM / 相位溢出）按光线粒度降级，
不中断整批积分。
"""
from __future__ import annotations

import numpy as np

from .config import OpticalConfig
from .errors import E_GEOM
from .surface import HeightField

STATUS_OK = "OK"
STATUS_DEGRADED = "DEGRADED"


def chief_opl(surface: HeightField, cfg: OpticalConfig, field_idx: int):
    """单视场主光线光程（参考球口径），失败返回 None。"""
    theta = cfg.field_angles[field_idx]
    d = np.array([np.sin(theta), 0.0, -np.cos(theta)])
    o = np.array([[0.0, 0.0, cfg.entrance_z]])
    t_c, p_c, e_c = surface.intersect(o, d[None, :])
    if e_c[0] is not None:
        return None
    n_c = surface.normal_at(np.array([p_c[0, 0]]), np.array([p_c[0, 1]]))[0]
    d2 = d - 2 * np.dot(d, n_c) * n_c
    center = np.array([cfg.focal_length * np.tan(theta), 0.0,
                       cfg.focal_length])
    radius = cfg.focal_length / np.cos(theta)
    q = p_c[0] - center
    b = float(np.dot(q, d2))
    disc = b * b - (float(np.dot(q, q)) - radius ** 2)
    t_s = -b - np.sqrt(max(disc, 0.0))
    return float(t_c[0] + t_s)


def trace_rays(surface: HeightField, rays, cfg: OpticalConfig):
    """追迹全部光线。返回逐光线结果列表（含失败光线的错误记录）。"""
    origins = np.array([r["origin"] for r in rays])
    dirs = np.array([r["direction"] for r in rays])
    _, pts, errs = surface.intersect(origins, dirs)

    # 各视场主光线：参考球（球心=主光线反射后 f 处）与 OPL 基准
    chief = {}
    for fi in range(len(cfg.field_angles)):
        theta = cfg.field_angles[fi]
        d = np.array([np.sin(theta), 0.0, -np.cos(theta)])
        o = np.array([[0.0, 0.0, cfg.entrance_z]])
        t_c, p_c, e_c = surface.intersect(o, d[None, :])
        if e_c[0] is not None:
            chief[fi] = None
            continue
        n_c = surface.normal_at(np.array([p_c[0, 0]]), np.array([p_c[0, 1]]))[0]
        d2 = d - 2 * np.dot(d, n_c) * n_c
        center = np.array([cfg.focal_length * np.tan(theta), 0.0,
                           cfg.focal_length])
        radius = cfg.focal_length / np.cos(theta)
        q = p_c[0] - center
        b = float(np.dot(q, d2))
        disc = b * b - (float(np.dot(q, q)) - radius ** 2)
        t_s = -b - np.sqrt(max(disc, 0.0))
        chief[fi] = {"center": center, "radius": radius,
                     "opl": float(t_c[0] + t_s)}

    results = []
    for k, ray in enumerate(rays):
        rid = ray["ray_id"]
        fi = ray["field"]
        rec = {
            "ray_id": rid, "field": fi, "status": STATUS_OK,
            "error": None, "opd": None, "phase": None,
            "hit": None, "image_point": None, "cell": None,
        }
        if errs[k] is not None:
            rec["status"] = STATUS_DEGRADED
            rec["error"] = {"code": errs[k][0], "reason": errs[k][1]}
            results.append(rec)
            continue
        if chief.get(fi) is None:
            rec["status"] = STATUS_DEGRADED
            rec["error"] = {"code": E_GEOM,
                            "reason": "主光线求交失败，无法建立 OPD 基准"}
            results.append(rec)
            continue

        p = pts[k]
        d = dirs[k]
        n = surface.normal_at(np.array([p[0]]), np.array([p[1]]))[0]
        d2 = d - 2 * np.dot(d, n) * n
        if d2[2] <= 1e-12:
            rec["status"] = STATUS_DEGRADED
            rec["error"] = {"code": E_GEOM, "reason": "反射方向退化（掠射或向下）"}
            results.append(rec)
            continue
        t2 = (cfg.focal_length - p[2]) / d2[2]
        if t2 <= 0:
            rec["status"] = STATUS_DEGRADED
            rec["error"] = {"code": E_GEOM, "reason": "像面交点在镜面后方"}
            results.append(rec)
            continue
        img = p + t2 * d2
        ch = chief[fi]
        q = p - ch["center"]
        b = float(np.dot(q, d2))
        disc = b * b - (float(np.dot(q, q)) - ch["radius"] ** 2)
        if disc < 0:
            rec["status"] = STATUS_DEGRADED
            rec["error"] = {"code": E_GEOM, "reason": "反射光线与参考球无交点"}
            results.append(rec)
            continue
        t_s = -b - float(np.sqrt(disc))
        chief_o = np.array([0.0, 0.0, cfg.entrance_z])
        pre = float(np.dot(origins[k] - chief_o, d))
        t1 = float(np.linalg.norm(p - origins[k]))
        opl = pre + t1 + t_s
        opd = opl - ch["opl"]
        phase = 2 * np.pi * opd / cfg.wavelength
        if not np.isfinite(phase) or abs(phase) > cfg.phase_overflow:
            rec["status"] = STATUS_DEGRADED
            rec["error"] = {"code": E_GEOM,
                            "reason": f"相位累积溢出 (|phase|={abs(phase):.3e})"}
            results.append(rec)
            continue

        rec["opd"] = float(opd)
        rec["phase"] = float(phase)
        rec["hit"] = [float(v) for v in p]
        rec["image_point"] = [float(img[0]), float(img[1]), float(img[2])]
        rec["cell"] = list(surface.cell_of(p[0], p[1]))
        results.append(rec)
    return results
