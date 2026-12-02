"""诊断叠加预览与触觉点阵预览（需求 8）。

把亚像素边缘点、拟合基元、真值多边形叠加到原图，标出超差区段与低置
信基元；并按凸点间距参数把置信度达标的轮廓栅格化为触觉点阵，输出
预览图与点阵覆盖率统计。
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

COLOR_GT = (60, 200, 60)        # 真值多边形：绿
COLOR_SUBPIX = (60, 220, 220)   # 亚像素点：青
COLOR_PRIM = (80, 120, 255)     # 拟合基元：蓝
COLOR_LOWCONF = (240, 220, 40)  # 低置信基元：黄
COLOR_EXCEED = (255, 60, 60)    # 超差区段：红


def _sample_primitive(prim, step=0.5):
    """把基元按弧长采样为 (N,2) 点列。"""
    p = prim["params"] if isinstance(prim, dict) else prim.params
    kind = prim["kind"] if isinstance(prim, dict) else prim.kind
    if kind == "line":
        p0 = np.array(p["p0"], dtype=float)
        p1 = np.array(p["p1"], dtype=float)
        n = max(2, int(np.hypot(*(p1 - p0)) / step) + 1)
        t = np.linspace(0, 1, n)[:, None]
        return p0 * (1 - t) + p1 * t
    center = np.array(p["center"], dtype=float)
    r = float(p["radius"])
    a0, a1 = float(p["angle_start"]), float(p["angle_end"])
    n = max(2, int(abs(a1 - a0) * r / step) + 1)
    ang = np.linspace(a0, a1, n)
    return np.stack([center[0] + r * np.cos(ang), center[1] + r * np.sin(ang)], axis=1)


def render_diagnostic(img, gt, subpix, prims, exceed_regions, out_path, scale=2):
    """叠加诊断图：真值多边形 + 亚像素点 + 基元 + 超差/低置信标注。"""
    h, w = img.shape
    base = Image.fromarray(img).convert("RGB").resize((w * scale, h * scale), Image.NEAREST)
    draw = ImageDraw.Draw(base)

    def S(xy):
        return (float(xy[0]) * scale, float(xy[1]) * scale)

    for sym in gt["symbols"]:
        poly = [S(p) for p in sym["polygon"]]
        draw.line(poly + [poly[0]], fill=COLOR_GT, width=1)
    for x, y in subpix.sub_xy:
        draw.point((x * scale, y * scale), fill=COLOR_SUBPIX)
    for prim in prims:
        pts = _sample_primitive(prim)
        color = COLOR_LOWCONF if prim.get("low_confidence") else COLOR_PRIM
        draw.line([S(p) for p in pts], fill=color, width=1)
    for region in exceed_regions:
        for idx in region["point_indices"]:
            x, y = subpix.sub_xy[idx]
            sx, sy = x * scale, y * scale
            draw.ellipse([sx - 2, sy - 2, sx + 2, sy + 2], outline=COLOR_EXCEED)
    base.save(out_path)
    return out_path


def render_braille(img_shape, prims, gt, cfg, out_path):
    """触觉点阵预览：置信度达标的基元轮廓栅格化为凸点点阵。

    返回覆盖率统计：真值边界被凸点覆盖的比例。
    """
    h, w = img_shape
    spacing = int(cfg["dot_spacing"])
    radius = float(cfg["dot_diameter"]) / 2.0
    dots = set()
    for prim in prims:
        if prim.get("low_confidence"):
            continue
        for x, y in _sample_primitive(prim, step=spacing / 4.0):
            gx = int(round(x / spacing)) * spacing
            gy = int(round(y / spacing)) * spacing
            if 0 <= gx < w and 0 <= gy < h:
                dots.add((gx, gy))
    canvas = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(canvas)
    for gx, gy in dots:
        draw.ellipse([gx - radius, gy - radius, gx + radius, gy + radius], fill=255)
    canvas.save(out_path)

    # 覆盖率：沿真值多边形边界密集采样，落在凸点邻域内的比例
    from .deviation import GroundTruth

    gtobj = GroundTruth(gt["symbols"])
    reach = spacing / 2.0
    covered = 0
    total = 0
    for _sid, p0, p1, _n in gtobj.segments:
        n = max(2, int(np.hypot(*(p1 - p0)) / 0.5) + 1)
        for t in np.linspace(0, 1, n):
            px, py = p0 * (1 - t) + p1 * t
            total += 1
            # 只检查最近的 4 个网格点，O(1) 查询
            bx, by = int(round(px / spacing)), int(round(py / spacing))
            hit = False
            for gx in (bx - 1, bx, bx + 1):
                for gy in (by - 1, by, by + 1):
                    dx, dy = gx * spacing, gy * spacing
                    if (gx * spacing, gy * spacing) in dots and \
                            abs(dx - px) <= reach and abs(dy - py) <= reach:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                covered += 1
    stats = {
        "dot_count": len(dots),
        "dot_spacing": spacing,
        "gt_boundary_samples": int(total),
        "covered_samples": int(covered),
        "coverage": (covered / total) if total else 0.0,
        "confident_primitives": sum(1 for p in prims if not p.get("low_confidence")),
        "total_primitives": len(prims),
    }
    return out_path, stats
