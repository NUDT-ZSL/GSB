"""在渲染预览上叠加诊断标注：接缝状态线、超限顶点圆点、异常区域着色。"""
from __future__ import annotations

import numpy as np

from .raster import project_points


def tint_anomaly(rgb_srgb: np.ndarray, anomaly: np.ndarray,
                color=(1.0, 0.10, 0.05), alpha: float = 0.62) -> np.ndarray:
    out = rgb_srgb.copy()
    mask = anomaly[..., None]
    red = np.asarray(color, dtype=np.float64)
    out = np.where(mask, out * (1 - alpha) + red * alpha, out)
    return np.clip(out, 0, 1)


def draw_segment(img: np.ndarray, p0, p1, color, thickness: int = 2) -> None:
    """在 uint8 HxWx3 图像上就地绘制线段（沿步长盖圆盘）。"""
    h, w = img.shape[:2]
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    length = float(np.hypot(x1 - x0, y1 - y0))
    steps = max(int(length / 0.6), 1)
    r = max(thickness // 2, 1)
    xs = np.linspace(x0, x1, steps + 1)
    ys = np.linspace(y0, y1, steps + 1)
    for cx, cy in zip(xs, ys):
        ix, iy = int(round(cx)), int(round(cy))
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy > r * r + 0.5:
                    continue
                x, y = ix + dx, iy + dy
                if 0 <= x < w and 0 <= y < h:
                    img[y, x] = color


def draw_disk(img: np.ndarray, cx: float, cy: float, radius: int, color) -> None:
    h, w = img.shape[:2]
    ix, iy = int(round(cx)), int(round(cy))
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy > radius * radius + 0.5:
                continue
            x, y = ix + dx, iy + dy
            if 0 <= x < w and 0 <= y < h:
                img[y, x] = color


def draw_seam_overlay(img_u8: np.ndarray, frame, scene, seam_analysis: dict,
                      draw_clean: bool = True) -> int:
    """按诊断状态给接缝边着色投影画线，返回绘制线段数。

    颜色约定（报告图例同步说明）:
        品红 = 切线基翻转（翻转清单）;  黄色 = 法线突变超阈值;
        蓝色 = UV 退化/奇异标记;        青色 = 正常接缝。
    """
    flip_keys = {(r["seam_id"], r["edge_a"], r["edge_b"]): r for r in seam_analysis["flip_rows"]}
    jump_keys = {(r["seam_id"], r["edge_a"], r["edge_b"]): r for r in seam_analysis["jump_rows"]}
    count = 0
    for s in scene.seams:
        ca = scene.component(s["component_a"])
        ea = s["edge_a"]
        P = ca.V[[ea[0], ea[1]]]
        sx, sy, zc = project_points(frame, P)
        if np.any(zc <= 0.05):
            continue
        key = (s["seam_id"], f"{ea[0]}-{ea[1]}", f"{s['edge_b'][0]}-{s['edge_b'][1]}")
        fr = flip_keys.get(key)
        jr = jump_keys.get(key)
        if fr is not None and fr["is_flip"]:
            color, thick = (255, 0, 255), 2
        elif jr is not None and jr["above_threshold"]:
            color, thick = (255, 215, 0), 2
        elif (fr is not None and (fr["tangent_marker_a"] or fr["tangent_marker_b"])):
            color, thick = (70, 150, 255), 2
        elif draw_clean:
            color, thick = (110, 215, 235), 1
        else:
            continue
        p0 = (float(sx[0]), float(sy[0]))
        p1 = (float(sx[1]), float(sy[1]))
        if not (0 <= max(p0[0], p1[0]) < img_u8.shape[1] and
                0 <= max(p0[1], p1[1]) < img_u8.shape[0] and
                min(p0[0], p1[0]) < img_u8.shape[1] and
                min(p0[1], p1[1]) < img_u8.shape[0]):
            continue
        draw_segment(img_u8, p0, p1, color, thick)
        count += 1
    return count


def draw_error_vertices(img_u8: np.ndarray, frame, scene,
                       annotated_rows: list[dict], radius: int = 3) -> int:
    """把交叉标注中的超限顶点投影为红色圆点（仅画与接缝邻近的重点项）。"""
    if not annotated_rows:
        return 0
    pts = np.array([[r["x"], r["y"], r["z"]] for r in annotated_rows])
    sx, sy, zc = project_points(frame, pts)
    count = 0
    for i, r in enumerate(annotated_rows):
        if zc[i] <= 0.05:
            continue
        if r.get("diagnosis") == "geometry_survey_error_suspect":
            color = (255, 60, 60)
        else:
            color = (255, 160, 40)
        draw_disk(img_u8, float(sx[i]), float(sy[i]), radius, color)
        count += 1
    return count


def angle_colormap(angle_map: np.ndarray, vmax: float = 60.0) -> np.ndarray:
    """把夹角图染成蓝->青->绿->黄->红 的诊断热力图（背景透明黑）。"""
    a = np.clip(angle_map / vmax, 0, 1)
    h, w = angle_map.shape
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    valid = angle_map >= 0
    t = a[valid]
    stops = np.array([[0, 0, 60], [0, 120, 255], [0, 220, 180],
                      [255, 230, 0], [255, 40, 20]], dtype=np.float64)
    pos = t * (len(stops) - 1)
    idx = np.clip(np.floor(pos).astype(int), 0, len(stops) - 2)
    frac = (pos - idx)[..., None]
    col = stops[idx] * (1 - frac) + stops[idx + 1] * frac
    rgb[valid] = np.clip(col, 0, 255).astype(np.uint8)
    return rgb
