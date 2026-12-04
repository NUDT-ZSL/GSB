"""按固定种子合成宝石表面/切面图像，并落盘内嵌缺陷真值与预标注参考。

画面元素：宝石底色与径向明暗、刻面多边形与刻面棱线、崩边缺口、表面划痕、
表面瑕疵云斑、反光高光与传感器噪声。每个场景显式构造退化情形：
划痕贴近棱线、崩边极小、反光覆盖划痕、类别矛盾（崩边/划痕同位）、
表面瑕疵与线性裂隙候选大面积重叠、纯反光噪声无真值。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

from . import pngio
from .config import ensure_dir, resolve_path
from .geometry import bbox_from_points, polygon_mask
from .io_utils import write_json

CATEGORY_ZH = {"chip": "崩边", "scratch": "划痕", "surface_flaw": "表面瑕疵"}


# ---------------------------------------------------------------------------
# 基础绘制工具
# ---------------------------------------------------------------------------


def _line_coverage(shape: Tuple[int, int], p1: Sequence[float], p2: Sequence[float], width: float) -> np.ndarray:
    height, width_px = shape
    grid_y, grid_x = np.mgrid[0:height, 0:width_px]
    px = grid_x.astype(np.float64) + 0.5
    py = grid_y.astype(np.float64) + 0.5
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy + 1e-12
    t = np.clip(((px - x1) * dx + (py - y1) * dy) / length_sq, 0.0, 1.0)
    dist = np.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
    return np.clip(width / 2.0 + 0.75 - dist, 0.0, 1.0)


def _blend(img: np.ndarray, coverage: np.ndarray, color: Sequence[float], alpha: float = 1.0) -> None:
    """就地把 ``color`` 按 coverage(0..1) 与 alpha 混合进 float 图像。"""
    cov = np.clip(coverage * alpha, 0.0, 1.0).astype(np.float64)[:, :, None]
    color_arr = np.asarray(color, dtype=np.float64)
    img[:] = img * (1.0 - cov) + color_arr * cov


def _draw_line(img: np.ndarray, p1: Sequence[float], p2: Sequence[float], width: float,
               color: Sequence[float], alpha: float = 1.0) -> None:
    cov = _line_coverage(img.shape[:2], p1, p2, width)
    _blend(img, cov, color, alpha)


def _draw_polygon(img: np.ndarray, points: Sequence[Sequence[float]], color: Sequence[float],
                  alpha: float = 1.0) -> np.ndarray:
    mask = polygon_mask(img.shape[:2], points).astype(np.float64)
    _blend(img, mask, color, alpha)
    return mask


def _radial_coverage(shape: Tuple[int, int], center: Sequence[float], radius: float,
                     power: float = 2.0) -> np.ndarray:
    height, width = shape
    grid_y, grid_x = np.mgrid[0:height, 0:width]
    dist = np.hypot(grid_x + 0.5 - center[0], grid_y + 0.5 - center[1]) / max(radius, 1.0)
    return np.clip(1.0 - dist, 0.0, 1.0) ** power


# ---------------------------------------------------------------------------
# 宝石几何
# ---------------------------------------------------------------------------


def build_gem_geometry(cfg: Dict[str, Any], rng: np.random.Generator) -> Dict[str, Any]:
    size = int(cfg["sample"]["image_size"])
    center = (size / 2.0 + rng.uniform(-10, 10), size / 2.0 + rng.uniform(-10, 10))
    radius = size * float(cfg["sample"]["gem_radius_fraction"]) * rng.uniform(0.96, 1.03)
    rotation = rng.uniform(-0.18, 0.18)
    outer: List[Tuple[float, float]] = []
    for k in range(8):
        angle = rotation + k * np.pi / 4.0 + np.pi / 8.0
        r_k = radius * rng.uniform(0.94, 1.04)
        outer.append((center[0] + r_k * np.cos(angle), center[1] + r_k * np.sin(angle)))
    table_scale = rng.uniform(0.50, 0.56)
    table = [(center[0] + (x - center[0]) * table_scale, center[1] + (y - center[1]) * table_scale) for x, y in outer]
    facet_segments: List[Dict[str, Any]] = []
    for k in range(8):
        facet_segments.append({"p1": outer[k], "p2": table[k], "kind": "ridge", "index": k})
    for k in range(8):
        facet_segments.append({"p1": table[k], "p2": table[(k + 1) % 8], "kind": "table_edge", "index": k})
    for k in range(8):
        facet_segments.append({"p1": outer[k], "p2": outer[(k + 1) % 8], "kind": "rim", "index": k})
    extra = [
        (table[1], table[5]),
        (table[3], table[7]),
    ]
    for idx, (p1, p2) in enumerate(extra):
        facet_segments.append({"p1": p1, "p2": p2, "kind": "table_diagonal", "index": 100 + idx})
    palette = cfg["sample"]["palette_rgb"]
    base = np.asarray(palette[int(rng.integers(0, len(palette)))], dtype=np.float64)
    return {"size": size, "center": center, "radius": radius, "outer": outer,
            "table": table, "facet_segments": facet_segments, "base": base}


def _render_gem_body(img: np.ndarray, cfg: Dict[str, Any], rng: np.random.Generator, geom: Dict[str, Any]) -> None:
    size = geom["size"]
    center = geom["center"]
    base = geom["base"]
    outer = geom["outer"]
    shape = img.shape[:2]
    gem_mask = polygon_mask(shape, outer).astype(np.float64)
    grid_y, grid_x = np.mgrid[0:size, 0:size]
    dist_norm = np.hypot(grid_x + 0.5 - center[0], grid_y + 0.5 - center[1]) / geom["radius"]
    shading = 1.0 + 0.13 * np.clip(1.0 - dist_norm, 0.0, 1.0) - 0.05 * np.clip(dist_norm - 0.7, 0.0, 1.0)
    gem_color = base[None, None, :] * shading[:, :, None]
    cov = gem_mask[:, :, None]
    img[:] = img * (1.0 - cov) + gem_color * cov

    table = geom["table"]
    for k in range(8):
        quad = [outer[k], outer[(k + 1) % 8], table[(k + 1) % 8], table[k]]
        factor = rng.uniform(0.82, 1.14)
        mask = polygon_mask(shape, quad).astype(np.float64)[:, :, None]
        img[:] = np.where(mask > 0, img * factor, img)
    table_mask = polygon_mask(shape, table).astype(np.float64)[:, :, None]
    img[:] = np.where(table_mask > 0, img * 1.07, img)

    line_cfg = cfg["synthesis"]
    width = float(line_cfg["facet_line_width"])
    dark = base * (1.0 - float(line_cfg["facet_line_darkening"]))
    light = np.clip(base * (1.0 + float(line_cfg["facet_line_lightening"])) + 18, 0, 255)
    for seg in geom["facet_segments"]:
        if seg["kind"] == "rim":
            _draw_line(img, seg["p1"], seg["p2"], width + 1.2, dark * 0.8, alpha=0.9)
            _draw_line(img, seg["p1"], seg["p2"], max(1.0, width - 0.6), light, alpha=0.35)
        elif seg["kind"] == "table_edge":
            _draw_line(img, seg["p1"], seg["p2"], width, dark, alpha=0.85)
            _draw_line(img, seg["p1"], seg["p2"], 1.0, light, alpha=0.30)
        else:
            _draw_line(img, seg["p1"], seg["p2"], width, dark, alpha=0.8)
            _draw_line(img, seg["p1"], seg["p2"], 1.0, light, alpha=0.28)


# ---------------------------------------------------------------------------
# 缺陷绘制
# ---------------------------------------------------------------------------

def _unit(v: Sequence[float]) -> Tuple[float, float]:
    length = float(np.hypot(v[0], v[1])) + 1e-12
    return (v[0] / length, v[1] / length)


def draw_chip(img: np.ndarray, rng: np.random.Generator, cfg: Dict[str, Any], image_id: str,
              index: int, anchor: Sequence[float], inward: Sequence[float], size: float,
              tags: List[str]) -> Dict[str, Any]:
    base = None  # 颜色直接使用固定缺口色与高光色
    inward_u = _unit(inward)
    tangent = (-inward_u[1], inward_u[0])
    half_w = size * rng.uniform(0.85, 1.45)
    depth = size * rng.uniform(0.75, 1.25)
    a = (anchor[0] - tangent[0] * half_w, anchor[1] - tangent[1] * half_w)
    b = (anchor[0] + tangent[0] * half_w, anchor[1] + tangent[1] * half_w)
    p1 = (anchor[0] - tangent[0] * half_w * 0.45 + inward_u[0] * depth * rng.uniform(0.45, 0.85),
          anchor[1] - tangent[1] * half_w * 0.45 + inward_u[1] * depth * rng.uniform(0.45, 0.85))
    p2 = (anchor[0] + inward_u[0] * depth * rng.uniform(0.85, 1.30),
          anchor[1] + inward_u[1] * depth * rng.uniform(0.85, 1.30))
    p3 = (anchor[0] + tangent[0] * half_w * 0.45 + inward_u[0] * depth * rng.uniform(0.45, 0.85),
          anchor[1] + tangent[1] * half_w * 0.45 + inward_u[1] * depth * rng.uniform(0.45, 0.85))
    notch = [a, p1, p2, p3, b]
    _draw_polygon(img, notch, [12, 10, 14], alpha=0.96)
    _draw_polygon(img, [p1, p2, p3], [38, 34, 42], alpha=0.8)
    rim_color = [214, 232, 232]
    for q1, q2 in [(a, p1), (p1, p2), (p2, p3), (p3, b)]:
        _draw_line(img, q1, q2, 1.4, rim_color, alpha=0.75)
    bbox = bbox_from_points(notch, pad=2, image_size=int(cfg["sample"]["image_size"]))
    severity = float(np.clip(0.22 + size / 22.0 * 0.72 + rng.uniform(-0.05, 0.08), 0.08, 1.0))
    return {
        "defect_id": f"{image_id}-D{index:02d}",
        "category": "chip",
        "category_zh": CATEGORY_ZH["chip"],
        "bbox_xyxy": bbox,
        "severity": round(severity, 3),
        "size_px": round(float(size), 2),
        "degenerate_tags": tags,
        "anchor": [round(float(anchor[0]), 2), round(float(anchor[1]), 2)],
    }


def draw_scratch(img: np.ndarray, rng: np.random.Generator, cfg: Dict[str, Any], image_id: str,
                 index: int, start: Sequence[float], angle: float, length: float,
                 width: float, tags: List[str], force_light: bool | None = None,
                 points_override: List[Tuple[float, float]] | None = None) -> Dict[str, Any]:
    if points_override is not None:
        points = [tuple(p) for p in points_override]
    else:
        points = [tuple(start)]
        steps = int(rng.integers(3, 6))
        step = length / steps
        for s in range(1, steps + 1):
            jitter = rng.uniform(-2.2, 2.2)
            along = step * s
            points.append((
                start[0] + np.cos(angle) * along + np.cos(angle + np.pi / 2) * jitter,
                start[1] + np.sin(angle) * along + np.sin(angle + np.pi / 2) * jitter,
            ))
    light = force_light if force_light is not None else bool(rng.integers(0, 2))
    if light:
        core_color = [226, 238, 236]
        glow_color = [190, 220, 214]
        alpha = float(rng.uniform(0.62, 0.92))
    else:
        core_color = [18, 16, 22]
        glow_color = [40, 36, 46]
        alpha = float(rng.uniform(0.6, 0.88))
    for i in range(len(points) - 1):
        _draw_line(img, points[i], points[i + 1], width + 2.4, glow_color, alpha=0.22)
    for i in range(len(points) - 1):
        _draw_line(img, points[i], points[i + 1], width, core_color, alpha=alpha)
    bbox = bbox_from_points(points, pad=max(2, int(round(width + 1))), image_size=int(cfg["sample"]["image_size"]))
    severity = float(np.clip(0.25 + length / 150.0 * 0.55 + width / 3.0 * 0.15 + rng.uniform(-0.04, 0.06), 0.1, 1.0))
    return {
        "defect_id": f"{image_id}-D{index:02d}",
        "category": "scratch",
        "category_zh": CATEGORY_ZH["scratch"],
        "bbox_xyxy": bbox,
        "severity": round(severity, 3),
        "length_px": round(float(length), 2),
        "width_px": round(float(width), 2),
        "degenerate_tags": tags,
        "polyline": [[round(float(x), 2), round(float(y), 2)] for x, y in points],
    }


def draw_surface_flaw(img: np.ndarray, rng: np.random.Generator, cfg: Dict[str, Any], image_id: str,
                      index: int, center: Sequence[float], radius: float,
                      tags: List[str]) -> Dict[str, Any]:
    vertices = int(rng.integers(10, 15))
    elliptic = rng.uniform(0.72, 1.28)
    points: List[Tuple[float, float]] = []
    for k in range(vertices):
        angle = 2 * np.pi * k / vertices + rng.uniform(-0.12, 0.12)
        rad = radius * rng.uniform(0.62, 1.22)
        points.append((center[0] + np.cos(angle) * rad * elliptic,
                       center[1] + np.sin(angle) * rad))
    cloudy_light = bool(rng.integers(0, 2))
    flaw_color = [176, 182, 178] if cloudy_light else [34, 32, 40]
    mask = polygon_mask(img.shape[:2], points).astype(np.float64)
    from .geometry import box_blur
    soft = box_blur(mask, radius=3)
    alpha = float(rng.uniform(0.42, 0.72))
    _blend(img, soft, flaw_color, alpha=alpha)
    for _ in range(int(rng.integers(3, 9))):
        px = center[0] + rng.uniform(-radius * 0.6, radius * 0.6)
        py = center[1] + rng.uniform(-radius * 0.6, radius * 0.6)
        pr = rng.uniform(1.0, 2.8)
        cov = _radial_coverage(img.shape[:2], (px, py), pr, power=1.5)
        pit_color = [20, 18, 24] if cloudy_light else [150, 155, 150]
        _blend(img, cov, pit_color, alpha=0.55)
    bbox = bbox_from_points(points, pad=3, image_size=int(cfg["sample"]["image_size"]))
    severity = float(np.clip(0.3 + radius / 40.0 * 0.6 + rng.uniform(-0.05, 0.08), 0.1, 1.0))
    return {
        "defect_id": f"{image_id}-D{index:02d}",
        "category": "surface_flaw",
        "category_zh": CATEGORY_ZH["surface_flaw"],
        "bbox_xyxy": bbox,
        "severity": round(severity, 3),
        "radius_px": round(float(radius), 2),
        "degenerate_tags": tags,
        "center": [round(float(center[0]), 2), round(float(center[1]), 2)],
    }


def draw_reflection(img: np.ndarray, rng: np.random.Generator, center: Sequence[float],
                    radius: float, strength: float = 0.9) -> None:
    cov = _radial_coverage(img.shape[:2], center, radius, power=2.2)
    _blend(img, cov, [255, 255, 248], alpha=strength)
    core = _radial_coverage(img.shape[:2], center, radius * 0.35, power=1.6)
    _blend(img, core, [255, 255, 255], alpha=min(1.0, strength + 0.1))


def draw_sparkles(img: np.ndarray, rng: np.random.Generator, geom: Dict[str, Any], count: int) -> None:
    shape = img.shape[:2]
    gem_mask = polygon_mask(shape, geom["outer"])
    ys, xs = np.nonzero(gem_mask)
    if len(xs) == 0:
        return
    chosen = rng.choice(len(xs), size=min(count, len(xs)), replace=False)
    for idx in chosen:
        x, y = int(xs[idx]), int(ys[idx])
        brightness = float(rng.uniform(180, 255))
        img[y, x] = np.clip(img[y, x] + brightness * rng.uniform(0.5, 1.0), 0, 255)
        if rng.random() < 0.25:
            _draw_line(img, (x - 2, y), (x + 2, y), 1.0, [255, 255, 255], alpha=0.8)
            _draw_line(img, (x, y - 2), (x, y + 2), 1.0, [255, 255, 255], alpha=0.8)


# ---------------------------------------------------------------------------
# 场景编排
# ---------------------------------------------------------------------------

def _point_on_segment(p1: Sequence[float], p2: Sequence[float], frac: float) -> Tuple[float, float]:
    return (p1[0] + (p2[0] - p1[0]) * frac, p1[1] + (p2[1] - p1[1]) * frac)


def _inward_toward(anchor: Sequence[float], center: Sequence[float]) -> Tuple[float, float]:
    return _unit((center[0] - anchor[0], center[1] - anchor[1]))


def _point_segment_distance(p: Sequence[float], a: Sequence[float], b: Sequence[float]) -> float:
    px, py = p
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy + 1e-12
    t = float(np.clip(((px - ax) * dx + (py - ay) * dy) / length_sq, 0.0, 1.0))
    qx, qy = ax + t * dx, ay + t * dy
    return float(np.hypot(px - qx, py - qy))


def sample_clear_point(rng: np.random.Generator, geom: Dict[str, Any], size: int,
                       margin_frac: float = 0.6, min_line_dist: float = 16.0) -> Tuple[float, float]:
    """在宝石内部采样远离刻面棱线的点，使常规缺陷形成独立候选簇；
    刻意构造的贴线退化场景仍直接指定锚点。"""
    center = geom["center"]
    radius = geom["radius"] * margin_frac
    gem_mask = polygon_mask((size, size), geom["outer"])
    for _ in range(120):
        angle = float(rng.uniform(0, 2 * np.pi))
        rr = radius * np.sqrt(float(rng.uniform(0, 1)))
        point = (center[0] + rr * np.cos(angle), center[1] + rr * np.sin(angle))
        ix, iy = int(point[0]), int(point[1])
        if not (0 <= ix < size and 0 <= iy < size) or not gem_mask[iy, ix]:
            continue
        if all(_point_segment_distance(point, seg["p1"], seg["p2"]) >= min_line_dist for seg in geom["facet_segments"]):
            return point
    return center


def _pick_outer_anchor(rng: np.random.Generator, geom: Dict[str, Any], frac_range=(0.25, 0.75)) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    k = int(rng.integers(0, 8))
    rims = [s for s in geom["facet_segments"] if s["kind"] == "rim"]
    seg = rims[k]
    anchor = _point_on_segment(seg["p1"], seg["p2"], float(rng.uniform(*frac_range)))
    inward = _inward_toward(anchor, geom["center"])
    return anchor, inward


def render_scenario(cfg: Dict[str, Any], spec: Dict[str, Any]) -> Tuple[np.ndarray, Dict[str, Any]]:
    seed = int(cfg["seed"]) + int(spec.get("seed_offset", 0)) * 1009
    rng = np.random.default_rng(seed)
    size = int(cfg["sample"]["image_size"])
    image_id = spec["image_id"]
    scenario = spec["scenario"]
    syn = cfg["synthesis"]

    bg = np.asarray(cfg["sample"]["background_rgb"], dtype=np.float64)
    img = np.zeros((size, size, 3), dtype=np.float64) + bg
    geom = build_gem_geometry(cfg, rng)
    _render_gem_body(img, cfg, rng, geom)

    defects: List[Dict[str, Any]] = []
    dindex = 1

    def add_chip(anchor, inward, size_px, tags):
        nonlocal dindex
        record = draw_chip(img, rng, cfg, image_id, dindex, anchor, inward, size_px, tags)
        defects.append(record)
        dindex += 1
        return record

    def add_scratch(start, angle, length, width, tags, **kwargs):
        nonlocal dindex
        record = draw_scratch(img, rng, cfg, image_id, dindex, start, angle, length, width, tags, **kwargs)
        defects.append(record)
        dindex += 1
        return record

    def add_flaw(center, radius, tags):
        nonlocal dindex
        record = draw_surface_flaw(img, rng, cfg, image_id, dindex, center, radius, tags)
        defects.append(record)
        dindex += 1
        return record

    def rand_inside_gem(margin_frac=0.55):
        c = geom["center"]
        r = geom["radius"] * margin_frac
        for _ in range(50):
            angle = rng.uniform(0, 2 * np.pi)
            rr = r * np.sqrt(rng.uniform(0, 1))
            p = (c[0] + rr * np.cos(angle), c[1] + rr * np.sin(angle))
            if polygon_mask((size, size), geom["outer"])[int(p[1]), int(p[0])]:
                return p
        return c

    if scenario in ("normal_mixed", "normal_mixed_2"):
        anchor, inward = _pick_outer_anchor(rng, geom)
        add_chip(anchor, inward, float(rng.uniform(*syn["chip_size_range"])), [])
        for _ in range(2 if scenario == "normal_mixed" else 3):
            start = sample_clear_point(rng, geom, size, margin_frac=0.6, min_line_dist=18.0)
            add_scratch(start, float(rng.uniform(0, np.pi)), float(rng.uniform(*syn["scratch_length_range"])),
                        float(rng.uniform(*syn["scratch_width_range"])), [])
        add_flaw(sample_clear_point(rng, geom, size, 0.55, 18.0),
                 float(rng.uniform(*syn["surface_flaw_radius_range"])), [])

    elif scenario == "scratch_near_facet_edge":
        ridges = [s for s in geom["facet_segments"] if s["kind"] == "ridge"]
        seg = ridges[int(rng.integers(0, len(ridges)))]
        p1, p2 = seg["p1"], seg["p2"]
        direction = _unit((p2[0] - p1[0], p2[1] - p1[1]))
        normal = (-direction[1], direction[0])
        mid = _point_on_segment(p1, p2, float(rng.uniform(0.35, 0.65)))
        gap = float(rng.uniform(*syn["scratch_near_edge_gap_range"]))
        start_center = (mid[0] + normal[0] * gap, mid[1] + normal[1] * gap)
        length = float(rng.uniform(70, 125))
        start = (start_center[0] - direction[0] * length / 2, start_center[1] - direction[1] * length / 2)
        angle = np.arctan2(direction[1], direction[0])
        add_scratch(start, angle, length, float(rng.uniform(1.2, 2.2)), ["scratch_near_facet_edge"])
        anchor, inward = _pick_outer_anchor(rng, geom)
        add_chip(anchor, inward, float(rng.uniform(*syn["chip_size_range"])), [])

    elif scenario == "tiny_chip":
        anchor, inward = _pick_outer_anchor(rng, geom, frac_range=(0.3, 0.7))
        add_chip(anchor, inward, float(rng.uniform(*syn["chip_tiny_size_range"])), ["tiny_chip"])
        add_scratch(sample_clear_point(rng, geom, size, 0.55, 18.0), float(rng.uniform(0, np.pi)),
                    float(rng.uniform(55, 110)), float(rng.uniform(1.1, 2.0)), [])
        add_flaw(sample_clear_point(rng, geom, size, 0.5, 18.0), float(rng.uniform(14, 26)), [])

    elif scenario == "reflection_covers_scratch":
        start = sample_clear_point(rng, geom, size, 0.45, 16.0)
        angle = float(rng.uniform(0, np.pi))
        length = float(rng.uniform(110, 160))
        scratch = add_scratch(start, angle, length, float(rng.uniform(1.4, 2.4)),
                              ["reflection_covers_scratch"], force_light=True)
        mid = scratch["polyline"][len(scratch["polyline"]) // 2]
        refl_r = float(rng.uniform(*syn["reflection_radius_range"])) * 0.9
        draw_reflection(img, rng, mid, refl_r, strength=float(rng.uniform(0.82, 0.97)))
        add_chip(*_pick_outer_anchor(rng, geom), float(rng.uniform(*syn["chip_size_range"])), [])

    elif scenario == "contradiction_chip_scratch":
        ridges = [s for s in geom["facet_segments"] if s["kind"] == "ridge"]
        seg = ridges[int(rng.integers(0, len(ridges)))]
        p1, p2 = seg["p1"], seg["p2"]
        anchor = _point_on_segment(p1, p2, float(rng.uniform(0.30, 0.55)))
        direction = _unit((p2[0] - p1[0], p2[1] - p1[1]))
        normal = (-direction[1], direction[0])
        add_chip(anchor, normal, float(rng.uniform(12, 19)), ["category_contradiction_chip_on_facet_line"])
        add_scratch(sample_clear_point(rng, geom, size, 0.6, 18.0), float(rng.uniform(0, np.pi)),
                    float(rng.uniform(60, 110)), float(rng.uniform(1.2, 2.2)), [])
        add_flaw(sample_clear_point(rng, geom, size, 0.55, 18.0), float(rng.uniform(16, 30)), [])

    elif scenario == "overlap_flaw_crack":
        ridges = [s for s in geom["facet_segments"] if s["kind"] == "ridge"]
        seg = ridges[int(rng.integers(0, len(ridges)))]
        p1, p2 = seg["p1"], seg["p2"]
        direction = _unit((p2[0] - p1[0], p2[1] - p1[1]))
        angle = np.arctan2(direction[1], direction[0])
        mid = _point_on_segment(p1, p2, float(rng.uniform(0.4, 0.6)))
        length = float(rng.uniform(90, 140))
        start = (mid[0] - direction[0] * length / 2, mid[1] - direction[1] * length / 2)
        add_scratch(start, angle, length, float(rng.uniform(1.4, 2.6)), ["facet_crack_linear"])
        add_flaw(mid, float(rng.uniform(26, 40)), ["spatial_overlap_cross_category"])
        add_chip(*_pick_outer_anchor(rng, geom), float(rng.uniform(*syn["chip_size_range"])), [])

    elif scenario == "multiple_scratches":
        for _ in range(int(rng.integers(3, 5))):
            add_scratch(sample_clear_point(rng, geom, size, 0.62, 18.0), float(rng.uniform(0, np.pi)),
                        float(rng.uniform(*syn["scratch_length_range"])),
                        float(rng.uniform(*syn["scratch_width_range"])), [])

    elif scenario == "chip_cluster":
        anchor, inward = _pick_outer_anchor(rng, geom)
        tangent = (-inward[1], inward[0])
        for offset in (-16, 0, 16):
            shifted = (anchor[0] + tangent[0] * offset + inward[0] * abs(offset) * 0.15,
                       anchor[1] + tangent[1] * offset + inward[1] * abs(offset) * 0.15)
            add_chip(shifted, inward, float(rng.uniform(9, 17)), ["chip_cluster"])

    elif scenario == "surface_flaws":
        for _ in range(2):
            add_flaw(sample_clear_point(rng, geom, size, 0.55, 18.0),
                     float(rng.uniform(*syn["surface_flaw_radius_range"])), [])
        add_scratch(sample_clear_point(rng, geom, size, 0.55, 18.0), float(rng.uniform(0, np.pi)),
                    float(rng.uniform(50, 100)), float(rng.uniform(1.1, 2.0)), [])

    elif scenario == "reflection_noise_only":
        pass  # 无真值缺陷，仅反光与噪声

    elif scenario == "degenerate_combo":
        ridges = [s for s in geom["facet_segments"] if s["kind"] == "ridge"]
        seg = ridges[0]
        p1, p2 = seg["p1"], seg["p2"]
        direction = _unit((p2[0] - p1[0], p2[1] - p1[1]))
        normal = (-direction[1], direction[0])
        mid = _point_on_segment(p1, p2, 0.5)
        gap = float(rng.uniform(3.0, 6.0))
        center_line = (mid[0] + normal[0] * gap, mid[1] + normal[1] * gap)
        length = 120.0
        add_scratch((center_line[0] - direction[0] * length / 2, center_line[1] - direction[1] * length / 2),
                     np.arctan2(direction[1], direction[0]), length, 1.8,
                     ["scratch_near_facet_edge", "reflection_covers_scratch"], force_light=True)
        cover_mid = center_line
        draw_reflection(img, rng, cover_mid, 20.0, strength=0.9)
        anchor, inward = _pick_outer_anchor(rng, geom)
        add_chip(anchor, inward, float(rng.uniform(*syn["chip_tiny_size_range"])), ["tiny_chip"])
        add_flaw(sample_clear_point(rng, geom, size, 0.5, 18.0), float(rng.uniform(16, 28)), [])

    else:
        raise ValueError(f"未知场景: {scenario}")

    # 反光高光（噪声场景数量更多、更大）
    refl_range = syn["reflection_count_range"]
    reflection_count = int(rng.integers(refl_range[0], refl_range[1] + 1))
    if scenario == "reflection_noise_only":
        reflection_count = 4
    for _ in range(reflection_count):
        draw_reflection(img, rng, rand_inside_gem(0.7),
                        float(rng.uniform(*syn["reflection_radius_range"])),
                        strength=float(rng.uniform(0.45, 0.85)))
    sparkle_range = syn["sparkle_count_range"]
    draw_sparkles(img, rng, geom, int(rng.integers(sparkle_range[0], sparkle_range[1] + 1)))

    # 传感器噪声与暗角
    img += rng.normal(0.0, float(syn["sensor_noise_sigma"]), img.shape)
    grid_y, grid_x = np.mgrid[0:size, 0:size]
    vignette = 1.0 - 0.10 * np.clip(
        np.hypot(grid_x + 0.5 - geom["center"][0], grid_y + 0.5 - geom["center"][1]) / geom["radius"] - 0.6,
        0.0, 1.0) ** 2
    img *= vignette[:, :, None]
    rgb = np.clip(np.round(img), 0, 255).astype(np.uint8)

    truth = {
        "image_id": image_id,
        "seed": int(cfg["seed"]),
        "seed_offset": int(spec.get("seed_offset", 0)),
        "scenario": scenario,
        "width": size,
        "height": size,
        "embedded_chunk_keyword": "defect_truth",
        "defect_categories": sorted({d["category"] for d in defects}),
        "defects": defects,
    }
    return rgb, truth


def build_reference_boxes(cfg: Dict[str, Any], truth: Dict[str, Any]) -> Dict[str, Any]:
    """由内嵌真值生成“预标注参考”目录内容：框位带确定性抖动，类别保持正确。"""
    rng = np.random.default_rng(int(cfg["seed"]) + int(truth.get("seed_offset", 0)) * 1009 + 777_777)
    boxes = []
    for idx, defect in enumerate(truth["defects"], start=1):
        x1, y1, x2, y2 = defect["bbox_xyxy"]
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        scale = float(rng.uniform(0.92, 1.10))
        w = (x2 - x1) * scale
        h = (y2 - y1) * scale
        jx = float(rng.integers(-6, 7))
        jy = float(rng.integers(-6, 7))
        box = [
            max(0, int(round(cx - w / 2 + jx))),
            max(0, int(round(cy - h / 2 + jy))),
            min(truth["width"], int(round(cx + w / 2 + jx))),
            min(truth["height"], int(round(cy + h / 2 + jy))),
        ]
        boxes.append({
            "ref_box_id": f"{truth['image_id']}-REF{idx:02d}",
            "category": defect["category"],
            "category_zh": CATEGORY_ZH[defect["category"]],
            "bbox_xyxy": box,
            "severity": defect["severity"],
            "derived_from_defect_id": defect["defect_id"],
            "annotation_source": "pre_annotation_store_v1",
            "box_jitter_px": [round(jx, 1), round(jy, 1)],
        })
    return {
        "image_id": truth["image_id"],
        "reference_set_id": f"PREANNOT-{cfg['seed']}",
        "seed": int(cfg["seed"]),
        "width": truth["width"],
        "height": truth["height"],
        "boxes": boxes,
    }


def generate_dataset(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """生成全部样本图像、内嵌真值侧车文件与预标注参考文件，返回图像记录列表。"""
    image_dir = ensure_dir(resolve_path(cfg, "image_dir"))
    gt_dir = ensure_dir(resolve_path(cfg, "ground_truth_dir"))
    ref_dir = ensure_dir(resolve_path(cfg, "reference_dir"))
    records: List[Dict[str, Any]] = []
    for spec in cfg["sample"]["scenarios"]:
        image_id = spec["image_id"]
        rgb, truth = render_scenario(cfg, spec)
        image_path = image_dir / f"{image_id}.png"
        embedded = json.dumps(truth, ensure_ascii=True, sort_keys=True)
        pngio.write_png(image_path, rgb, text={"defect_truth": embedded})
        gt_path = gt_dir / f"{image_id}.json"
        write_json(gt_path, truth)
        reference = build_reference_boxes(cfg, truth)
        ref_path = ref_dir / f"{image_id}.json"
        write_json(ref_path, reference)
        records.append({
            "image_id": image_id,
            "scenario": spec["scenario"],
            "image_path": str(image_path),
            "ground_truth_path": str(gt_path),
            "reference_path": str(ref_path),
            "defect_count": len(truth["defects"]),
        })
    return records


def load_dataset_inputs(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从落盘文件读回图像（PNG 解码）、真值与预标注参考。"""
    image_dir = resolve_path(cfg, "image_dir")
    gt_dir = resolve_path(cfg, "ground_truth_dir")
    ref_dir = resolve_path(cfg, "reference_dir")
    inputs = []
    for gt_path in sorted(gt_dir.glob("*.json")):
        truth = json.loads(gt_path.read_text(encoding="utf-8"))
        image_id = truth["image_id"]
        image_path = image_dir / f"{image_id}.png"
        rgb, text = pngio.read_png_with_text(image_path)
        ref_path = ref_dir / f"{image_id}.json"
        reference = json.loads(ref_path.read_text(encoding="utf-8"))
        inputs.append({
            "image_id": image_id,
            "scenario": truth.get("scenario", ""),
            "image_path": str(image_path),
            "rgb": rgb,
            "truth": truth,
            "reference": reference,
            "embedded_truth_ok": text.get("defect_truth") == json.dumps(truth, ensure_ascii=True, sort_keys=True),
        })
    return inputs
