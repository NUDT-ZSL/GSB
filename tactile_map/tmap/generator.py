"""确定性地图样本生成器（需求 7）。

按固定种子产出多分辨率地图区域灰度图：矩形建筑、圆弧道路、细线道路、
噪声斑点；同时输出解析真值多边形与真值几何参数。支持注入高斯模糊与
椒盐噪声以构造低置信场景。所有随机性来自 numpy 的 SeedSequence，可复现。
"""

from __future__ import annotations

import json
import math
import os

import numpy as np
from PIL import Image

SUPERSAMPLE = 4  # 超采样抗锯齿，让边缘携带亚像素信息


def _downsample(canvas: np.ndarray, ss: int) -> np.ndarray:
    h, w = canvas.shape
    return canvas.reshape(h // ss, ss, w // ss, ss).mean(axis=(1, 3))


def _arc_polygon(cx, cy, r_out, r_in, a0, a1, step_deg=3.0):
    """扇环（圆弧道路）的解析真值多边形。"""
    n = max(4, int(abs(a1 - a0) / math.radians(step_deg)) + 1)
    angles = np.linspace(a0, a1, n)
    outer = [(cx + r_out * math.cos(a), cy + r_out * math.sin(a)) for a in angles]
    inner = [(cx + r_in * math.cos(a), cy + r_in * math.sin(a)) for a in angles[::-1]]
    return outer + inner


def _line_polygon(x0, y0, x1, y1, width):
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length * width / 2.0, dx / length * width / 2.0
    return [
        (x0 + nx, y0 + ny),
        (x1 + nx, y1 + ny),
        (x1 - nx, y1 - ny),
        (x0 - nx, y0 - ny),
    ]


def _paint_scene(cfg: dict, resolution):
    """在超采样画布上绘制场景，返回 (灰度画布, 符号清单)。"""
    width, height = resolution
    ss = SUPERSAMPLE
    rng = np.random.default_rng(cfg["seed"] * 100003 + width * 131 + height)
    canvas = np.full((height * ss, width * ss), 205.0)  # 纸面底色
    symbols = []
    sid = 0

    # 连续坐标：设备像素 i 覆盖 [i-0.5, i+0.5]，画布像素 j 的中心
    # 坐标为 (j+0.5)/ss - 0.5，保证块平均下采样后真值边界零偏差。
    gy, gx = np.mgrid[0 : height * ss, 0 : width * ss]
    gx = (gx + 0.5) / ss - 0.5
    gy = (gy + 0.5) / ss - 0.5

    # --- 矩形建筑 ---
    n_buildings = 3 + int(rng.integers(0, 2))
    for _ in range(n_buildings):
        bw = int(rng.integers(width // 8, width // 4))
        bh = int(rng.integers(height // 8, height // 4))
        bx = int(rng.integers(4, max(5, width - bw - 4)))
        by = int(rng.integers(4, max(5, height - bh - 4)))
        gray = float(rng.uniform(70.0, 110.0))
        mask = (gx >= bx) & (gx < bx + bw) & (gy >= by) & (gy < by + bh)
        canvas[mask] = gray
        symbols.append(
            {
                "id": sid,
                "type": "building",
                "polygon": [(bx, by), (bx + bw, by), (bx + bw, by + bh), (bx, by + bh)],
                "geometry": {"rect": [bx, by, bw, bh], "gray": gray},
            }
        )
        sid += 1

    # --- 圆弧道路（扇环） ---
    n_arcs = 1 + int(rng.integers(0, 2))
    placed_arcs = []
    for _ in range(n_arcs):
        # 拒绝采样：圆弧道路之间保持分离，避免交叉口污染弧边界
        for _try in range(50):
            cx = float(rng.uniform(0.2, 0.8) * width)
            cy = float(rng.uniform(0.2, 0.8) * height)
            r_out = float(rng.uniform(0.25, 0.45) * min(width, height))
            if all(
                math.hypot(cx - ax, cy - ay) > 0.8 * (r_out + ar)
                for ax, ay, ar in placed_arcs
            ):
                break
        placed_arcs.append((cx, cy, r_out))
        road_w = float(rng.uniform(6.0, 12.0))
        r_in = max(4.0, r_out - road_w)
        a0 = float(rng.uniform(0, 2 * math.pi))
        sweep = float(rng.uniform(math.pi / 3, math.pi))
        a1 = a0 + sweep
        gray = float(rng.uniform(120.0, 150.0))
        rr = np.hypot(gy - cy, gx - cx)
        ang = np.arctan2(gy - cy, gx - cx) % (2 * math.pi)
        a0m, a1m = a0 % (2 * math.pi), a1 % (2 * math.pi)
        if a0m <= a1m:
            sector = (ang >= a0m) & (ang <= a1m)
        else:
            sector = (ang >= a0m) | (ang <= a1m)
        mask = (rr >= r_in) & (rr <= r_out) & sector
        canvas[mask] = gray
        symbols.append(
            {
                "id": sid,
                "type": "arc_road",
                "polygon": _arc_polygon(cx, cy, r_out, r_in, a0, a1),
                "geometry": {
                    "center": [cx, cy],
                    "radius_inner": r_in,
                    "radius_outer": r_out,
                    "angle_start": a0,
                    "angle_end": a1,
                    "gray": gray,
                },
            }
        )
        sid += 1

    # --- 细线道路 ---
    n_lines = 1 + int(rng.integers(0, 2))
    for _ in range(n_lines):
        x0 = float(rng.uniform(0.05, 0.4) * width)
        y0 = float(rng.uniform(0.05, 0.95) * height)
        x1 = float(rng.uniform(0.6, 0.95) * width)
        y1 = float(rng.uniform(0.05, 0.95) * height)
        lw = float(rng.uniform(2.0, 4.0))
        gray = float(rng.uniform(40.0, 70.0))
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy) or 1.0
        dist = np.abs(dy * gx - dx * gy + x1 * y0 - y1 * x0) / length
        t = ((gx - x0) * dx + (gy - y0) * dy) / (length * length)
        mask = (dist <= lw / 2.0) & (t >= 0.0) & (t <= 1.0)
        canvas[mask] = gray
        symbols.append(
            {
                "id": sid,
                "type": "line_road",
                "polygon": _line_polygon(x0, y0, x1, y1, lw),
                "geometry": {"p0": [x0, y0], "p1": [x1, y1], "width": lw, "gray": gray},
            }
        )
        sid += 1

    # --- 噪声斑点（传感器噪声，无真值符号；低对比小斑点） ---
    n_speckles = int(rng.integers(10, 25))
    for _ in range(n_speckles):
        sx = int(rng.integers(0, width * ss))
        sy = int(rng.integers(0, height * ss))
        rad = ss
        gray = float(np.clip(205.0 + rng.uniform(-45.0, 45.0), 0, 255))
        y0c, y1c = max(0, sy - rad), min(height * ss, sy + rad + 1)
        x0c, x1c = max(0, sx - rad), min(width * ss, sx + rad + 1)
        canvas[y0c:y1c, x0c:x1c] = gray

    return canvas, symbols


def _apply_degrade(img: np.ndarray, degrade: dict, seed: int) -> np.ndarray:
    """注入模糊 / 椒盐噪声，构造低置信场景。"""
    rng = np.random.default_rng(seed + 777)
    out = img.copy()
    if "blur_sigma" in degrade:
        from .edges import gaussian_smooth

        out = gaussian_smooth(out, float(degrade["blur_sigma"]))
    if "salt_pepper" in degrade:
        sp = degrade["salt_pepper"]
        x, y, w, h = sp["region"]
        p = float(sp.get("p", 0.08))
        sub = out[y : y + h, x : x + w]
        mask = rng.random(sub.shape)
        sub[mask < p / 2] = 0.0
        sub[(mask >= p / 2) & (mask < p)] = 255.0
    return out


def generate_dataset(cfg: dict, outdir: str, resolutions=None, degrade=None):
    """按配置生成一套样本。返回产出文件清单。"""
    os.makedirs(outdir, exist_ok=True)
    resolutions = resolutions or [tuple(cfg["resolution"])]
    degrade = degrade if degrade is not None else cfg.get("degrade", {})
    outputs = []
    for width, height in resolutions:
        canvas, symbols = _paint_scene(cfg, (width, height))
        img = _downsample(canvas, SUPERSAMPLE)
        # 传感器高斯噪声
        rng = np.random.default_rng(cfg["seed"] + 13)
        img = img + rng.normal(0.0, 1.5, img.shape)
        img = _apply_degrade(img, degrade, cfg["seed"])
        img = np.clip(img, 0, 255).round().astype(np.uint8)

        tag = f"{width}x{height}"
        img_path = os.path.join(outdir, f"map_{tag}.png")
        Image.fromarray(img, mode="L").save(img_path)

        gt = {
            "image": os.path.basename(img_path),
            "width": width,
            "height": height,
            "bit_depth": cfg["bit_depth"],
            "seed": cfg["seed"],
            "degrade": degrade,
            "symbols": symbols,
        }
        gt_path = os.path.join(outdir, f"gt_{tag}.json")
        with open(gt_path, "w", encoding="utf-8") as fh:
            json.dump(gt, fh, ensure_ascii=False, indent=1)
        outputs.append({"image": img_path, "gt": gt_path, "symbols": len(symbols)})
    return outputs
