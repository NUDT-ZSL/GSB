"""离屏渲染：成像路径三维视角预览 + 相位误差分布图。

同一输入与采样参数重复渲染逐像素一致；不同采样数保留参数快照。
"""
from __future__ import annotations

import hashlib
import json
import math
import os

import numpy as np
from PIL import Image, ImageDraw

PHASE_MAP_N = 128  # 相位累积网格分辨率

FIELD_COLORS = [(235, 90, 70), (70, 160, 235), (90, 200, 120),
                (220, 180, 60), (180, 110, 220)]


def splat_ray(sum_map, cnt_map, x_norm, y_norm, value, sign=1.0):
    """把一条光线的相位值双线性溅射到累积网格（sign=-1 用于增量撤销）。"""
    n = sum_map.shape[0]
    fx = (x_norm * 0.5 + 0.5) * (n - 1)
    fy = (y_norm * 0.5 + 0.5) * (n - 1)
    if fx < 0 or fy < 0 or fx > n - 1 or fy > n - 1:
        return
    i0 = min(int(math.floor(fx)), n - 2)
    j0 = min(int(math.floor(fy)), n - 2)
    tx, ty = fx - i0, fy - j0
    for di, dj, w in ((0, 0, (1 - tx) * (1 - ty)), (1, 0, tx * (1 - ty)),
                      (0, 1, (1 - tx) * ty), (1, 1, tx * ty)):
        sum_map[j0 + dj, i0 + di] += sign * w * value
        cnt_map[j0 + dj, i0 + di] += sign * w


def build_phase_map(rays, results, cfg, n=PHASE_MAP_N):
    """由有效光线（视场 0）累积相位误差强度图。返回 (均值图, sum, cnt)。"""
    sum_map = np.zeros((n, n), dtype=np.float64)
    cnt_map = np.zeros((n, n), dtype=np.float64)
    by_id = {r["ray_id"]: r for r in rays}
    for rec in results:
        if rec["status"] != "OK" or rec["field"] != 0:
            continue
        o = by_id[rec["ray_id"]]["origin"]
        splat_ray(sum_map, cnt_map, float(o[0]) / cfg.radius,
                  float(o[1]) / cfg.radius, rec["phase"])
    with np.errstate(invalid="ignore", divide="ignore"):
        mean_map = np.where(cnt_map > 0, sum_map / np.maximum(cnt_map, 1e-30),
                            np.nan)
    return mean_map, sum_map, cnt_map


def phase_map_summary(mean_map, cnt_map):
    valid = np.isfinite(mean_map)
    return {
        "shape": list(mean_map.shape),
        "valid_pixels": int(valid.sum()),
        "total_splat": float(cnt_map.sum()),
        "phase_min": float(np.nanmin(mean_map)) if valid.any() else None,
        "phase_max": float(np.nanmax(mean_map)) if valid.any() else None,
        "phase_mean": float(np.nanmean(mean_map)) if valid.any() else None,
    }


def _colormap(v):
    """v in [0,1] -> (r,g,b)，蓝-青-绿-黄-红 分段线性。"""
    stops = [(0.0, (30, 40, 160)), (0.25, (40, 170, 220)),
             (0.5, (60, 190, 90)), (0.75, (240, 220, 70)),
             (1.0, (200, 40, 30))]
    for (v0, c0), (v1, c1) in zip(stops, stops[1:]):
        if v <= v1:
            t = 0.0 if v1 == v0 else (v - v0) / (v1 - v0)
            return tuple(int(round(c0[k] + t * (c1[k] - c0[k]))) for k in range(3))
    return stops[-1][1]


def find_aberration_regions(mean_map, max_regions=5):
    """相位误差梯度显著区域：梯度 > mean+2std 的连通簇外接框。"""
    filled = np.where(np.isfinite(mean_map), mean_map, 0.0)
    gy, gx = np.gradient(filled)
    mag = np.hypot(gx, gy)
    valid = np.isfinite(mean_map)
    if not valid.any():
        return []
    thr = mag[valid].mean() + 2.0 * mag[valid].std()
    hot = (mag > thr) & valid
    n = hot.shape[0]
    seen = np.zeros_like(hot)
    regions = []
    for j in range(n):
        for i in range(n):
            if not hot[j, i] or seen[j, i]:
                continue
            stack = [(j, i)]
            seen[j, i] = True
            cells = []
            while stack:
                cj, ci = stack.pop()
                cells.append((cj, ci))
                for dj, di in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nj, ni = cj + dj, ci + di
                    if 0 <= nj < n and 0 <= ni < n and hot[nj, ni] \
                            and not seen[nj, ni]:
                        seen[nj, ni] = True
                        stack.append((nj, ni))
            if len(cells) >= 2:
                js = [c[0] for c in cells]
                is_ = [c[1] for c in cells]
                regions.append({
                    "box": [min(is_), min(js), max(is_), max(js)],
                    "cells": len(cells),
                    "peak_grad": float(max(mag[c] for c in cells)),
                })
    regions.sort(key=lambda r: -r["peak_grad"])
    return regions[:max_regions]


def _fill_nan(m):
    """确定性扩散填充：空洞像素取有限四邻域均值，迭代至填满。"""
    filled = m.copy()
    mask = np.isfinite(filled)
    for _ in range(4 * m.shape[0]):
        if mask.all():
            break
        acc = np.zeros_like(filled)
        cnt = np.zeros_like(filled)
        for dj, di in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            shifted = np.roll(np.where(mask, filled, 0.0), (dj, di), (0, 1))
            smask = np.roll(mask, (dj, di), (0, 1))
            acc += shifted * smask
            cnt += smask
        grow = (~mask) & (cnt > 0)
        filled = np.where(grow, acc / np.maximum(cnt, 1), filled)
        mask = mask | grow
    return np.where(mask, filled, 0.0)


def render_preview(path, surface, rays, results, cfg, mean_map, regions,
                   width=960, height=640):
    """渲染三维光路 + 相位分布双面板预览图。返回文件 sha256。"""
    img = Image.new("RGB", (width, height), (18, 20, 26))
    dr = ImageDraw.Draw(img)

    panel_w = width * 3 // 5
    cos30 = math.cos(math.radians(30))
    sin30 = math.sin(math.radians(30))
    scale = panel_w / (2.6 * cfg.radius)
    zscale = (height * 0.72) / (cfg.focal_length + cfg.entrance_z)
    cx, cy = panel_w // 2, int(height * 0.58)
    z_ref = cfg.focal_length * 0.5

    def proj(x, y, z):
        sx = cx + (x - y) * cos30 * scale
        sy = cy - (z - z_ref) * zscale + (x + y) * sin30 * 0.5 * scale
        return (sx, sy)

    n_grid = surface.n
    step = max(1, n_grid // 24)
    g = surface.coords
    z_tot = surface.total_z_grid()
    emin, emax = float(surface.grid.min()), float(surface.grid.max())
    espan = max(emax - emin, 1e-30)
    e_norm = (surface.grid - emin) / espan
    for j in range(0, n_grid, step):
        for i in range(0, n_grid - step, step):
            c = _colormap(float(e_norm[j, i]))
            dr.line([proj(g[i], g[j], z_tot[j, i]),
                     proj(g[i + step], g[j], z_tot[j, i + step])], fill=c)
    for i in range(0, n_grid, step):
        for j in range(0, n_grid - step, step):
            c = _colormap(float(e_norm[j, i]))
            dr.line([proj(g[i], g[j], z_tot[j, i]),
                     proj(g[i], g[j + step], z_tot[j + step, i])], fill=c)

    r = cfg.radius
    f = cfg.focal_length
    plane = [proj(-r, -r, f), proj(r, -r, f), proj(r, r, f), proj(-r, r, f)]
    dr.polygon(plane, outline=(110, 110, 130))

    by_id = {r["ray_id"]: r for r in rays}
    for rec in results:
        if rec["status"] != "OK":
            continue
        ray = by_id[rec["ray_id"]]
        color = FIELD_COLORS[rec["field"] % len(FIELD_COLORS)]
        o = ray["origin"]
        dr.line([proj(*o), proj(*rec["hit"]), proj(*rec["image_point"])],
                fill=color, width=1)

    spots = [rec["image_point"] for rec in results
             if rec["status"] == "OK" and rec["field"] == 0]
    if spots:
        sp = np.array(spots)
        cen = sp.mean(axis=0)
        rms_r = float(np.sqrt(np.mean((sp[:, 0] - cen[0]) ** 2
                                      + (sp[:, 1] - cen[1]) ** 2)))
        for p in spots[:: max(1, len(spots) // 200)]:
            sx, sy = proj(p[0], p[1], p[2])
            dr.ellipse([sx - 1, sy - 1, sx + 1, sy + 1], fill=(255, 240, 200))
        ccx, ccy = proj(cen[0], cen[1], cen[2])
        rr = max(rms_r * scale, 3.0)
        dr.ellipse([ccx - rr, ccy - rr, ccx + rr, ccy + rr],
                   outline=(255, 120, 60), width=2)
        dr.text((12, 10),
                f"3D view  focus RMS radius={rms_r * 1e3:.3f} mm",
                fill=(220, 220, 220))

    px0 = panel_w + 20
    py0 = 40
    psize = min(width - px0 - 20, height - 120)
    finite = np.isfinite(mean_map)
    if finite.any():
        disp = _fill_nan(mean_map)
        vmin = float(np.nanmin(mean_map))
        vmax = float(np.nanmax(mean_map))
        vspan = max(vmax - vmin, 1e-30)
        norm = (disp - vmin) / vspan
        rgb = np.zeros((*mean_map.shape, 3), dtype=np.uint8)
        for j in range(mean_map.shape[0]):
            for i in range(mean_map.shape[1]):
                rgb[j, i] = _colormap(float(np.clip(norm[j, i], 0.0, 1.0)))
        pm = Image.fromarray(rgb, "RGB").resize((psize, psize), Image.NEAREST)
        img.paste(pm, (px0, py0))
        n = mean_map.shape[0]
        for reg in regions:
            x0, y0, x1, y1 = reg["box"]
            dr.rectangle([px0 + x0 * psize / n, py0 + y0 * psize / n,
                          px0 + (x1 + 1) * psize / n, py0 + (y1 + 1) * psize / n],
                         outline=(255, 80, 60), width=2)
        dr.text((px0, 14),
                f"phase error (rad)  min={vmin:.2f} max={vmax:.2f}  "
                f"aberration regions={len(regions)}",
                fill=(220, 220, 220))
    else:
        dr.text((px0, 14), "phase error: no valid rays", fill=(220, 120, 120))

    dr.text((12, height - 24),
            f"mirror={cfg.mirror_id} seed={cfg.seed} "
            f"samples={cfg.rays_per_field}/field lambda={cfg.wavelength * 1e9:.1f}nm "
            f"f={cfg.focal_length}m D={cfg.aperture}m",
            fill=(150, 150, 160))

    img.save(path)
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def write_param_snapshot(path, cfg, extra=None):
    doc = {"config": cfg.snapshot()}
    if extra:
        doc.update(extra)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, sort_keys=True, indent=1)
    return path
