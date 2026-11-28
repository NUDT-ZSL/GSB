"""固定种子的确定性牙列合成样本生成器。

输出内容：
1. 口内照片（牙体 + 低对比牙龈 + 锐利备牙边缘）
2. 义齿形态设计图（独立设计画布）
3. 备牙边缘掩码（带区域编号）
4. 牙位特征点（设计坐标与照片坐标两套，真值仿射变换）
5. 解析真值（边缘折线、关键形态测量值、掩码区域编号）

随机性全部来自以种子派生的 numpy PCG64，同一 (seed, 参数) 两次运行
产生逐字节一致的像素与真值；不同种子的牙位/边缘参数独立抽取，
无法由一个种子的真值推断另一个种子。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import ERR_PARAM_RANGE, ERR_SEED, require
from .geometry import rasterize_polylines


@dataclass(frozen=True)
class SampleParams:
    photo_rows: int = 256
    photo_cols: int = 320
    design_rows: int = 224
    design_cols: int = 256
    tooth_count: int = 6
    edge_thickness: int = 1
    noise_sigma: float = 3.0


@dataclass
class SyntheticSample:
    photo: np.ndarray            # uint8 RGB
    design: np.ndarray           # uint8 RGB（设计画布）
    edge_mask: np.ndarray        # uint8，0 为背景，其余为区域编号
    design_edge_mask: np.ndarray  # uint8，设计画布上的编号边缘掩码
    design_landmarks: np.ndarray  # (N,2) (x,y)
    photo_landmarks: np.ndarray
    true_affine: np.ndarray       # 2x3，design -> photo
    truth: dict


def _rng_for(seed: int, tag: str) -> np.random.Generator:
    """每个子系统使用独立派生流，避免参数微调改变其它部分的随机序列。"""
    require(isinstance(seed, int) and 0 <= seed < 2**32, ERR_SEED,
            f"seed 必须是 [0, 2^32) 内的整数，收到 {seed!r}")
    digest = np.array([seed, sum(ord(c) for c in tag)], dtype=np.uint64)
    stream = int(np.random.SeedSequence(seed).generate_state(2)[0]) ^ int(digest.sum())
    return np.random.default_rng(np.random.PCG64(stream))


def validate_params(params: SampleParams) -> None:
    require(params.photo_rows >= 128 and params.photo_cols >= 128,
            ERR_PARAM_RANGE, "照片尺寸不能小于 128x128")
    require(params.design_rows >= 96 and params.design_cols >= 96,
            ERR_PARAM_RANGE, "设计画布尺寸不能小于 96x96")
    require(4 <= params.tooth_count <= 10, ERR_PARAM_RANGE, "牙位数量须在 [4,10]")
    require(0 <= params.noise_sigma <= 30, ERR_PARAM_RANGE, "噪声 sigma 须在 [0,30]")
    require(params.edge_thickness >= 1, ERR_PARAM_RANGE, "边缘厚度至少为 1 像素")


def _gum_base(rows: int, cols: int, rng: np.random.Generator) -> np.ndarray:
    """低对比牙龈背景：缓慢变化的粉色场，对比度刻意压低。"""
    yy, xx = np.meshgrid(np.linspace(0, 1, rows), np.linspace(0, 1, cols), indexing="ij")
    phase = rng.uniform(0, 2 * np.pi)
    field = np.sin(xx * 5.0 + phase) * 4.0 + np.cos(yy * 4.0) * 3.0
    base = np.empty((rows, cols, 3), dtype=np.float64)
    base[..., 0] = 178 + field          # R
    base[..., 1] = 120 + field * 0.7    # G
    base[..., 2] = 118 + field * 0.6    # B
    return base


def _tooth_centers(count: int, cols: int, rows: int, rng: np.random.Generator):
    margin = cols * 0.12
    xs = np.linspace(margin, cols - margin, count) + rng.normal(0, cols * 0.01, count)
    widths = np.full(count, (cols - 2 * margin) / count * 0.82)
    heights = rng.uniform(rows * 0.30, rows * 0.40, count)
    center_y = rows * 0.52 + rng.normal(0, rows * 0.02, count)
    return xs, center_y, widths, heights


def _ellipse_mask(rows: int, cols: int, cx: float, cy: float,
                  rx: float, ry: float) -> np.ndarray:
    yy, xx = np.meshgrid(np.arange(rows), np.arange(cols), indexing="ij")
    return ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0


def _prep_polyline(cx: float, cy: float, rx: float, ry: float,
                   rng: np.random.Generator) -> np.ndarray:
    """备牙边缘折线：牙冠下部一段带微小扰动的弧线（解析真值）。"""
    angles = np.linspace(np.pi * 0.18, np.pi * 0.82, 14)
    wobble = rng.normal(0, 0.012, angles.size)
    pts = np.empty((angles.size, 2))
    pts[:, 0] = cx + rx * 0.82 * np.cos(angles + wobble)
    pts[:, 1] = cy + ry * 0.55 * np.sin(angles) + ry * 0.18
    return pts


def generate_sample(seed: int, params: SampleParams | None = None) -> SyntheticSample:
    params = params or SampleParams()
    validate_params(params)
    rows, cols = params.photo_rows, params.photo_cols
    d_rows, d_cols = params.design_rows, params.design_cols
    rng = _rng_for(seed, "scene")

    photo = _gum_base(rows, cols, rng)
    design = np.zeros((d_rows, d_cols, 3), dtype=np.float64)
    design[..., :] = (245, 245, 248)

    xs, cy, widths, heights = _tooth_centers(params.tooth_count, cols, rows, rng)
    d_xs, d_cy, d_widths, d_heights = _tooth_centers(params.tooth_count, d_cols, d_rows,
                                                      _rng_for(seed, "design-scene"))

    photo_polylines: list[np.ndarray] = []
    design_polylines: list[np.ndarray] = []
    measurements = []
    region_records = []
    design_landmarks = []
    photo_landmarks = []

    for idx in range(params.tooth_count):
        region_id = idx + 1
        rx, ry = widths[idx] / 2.0, heights[idx] / 2.0
        tooth_tint = rng.uniform(-6, 6, 3)
        tooth_mask = _ellipse_mask(rows, cols, xs[idx], cy[idx], rx, ry)
        photo[tooth_mask] = np.clip([226, 220, 202] + tooth_tint, 0, 255)

        line = _prep_polyline(xs[idx], cy[idx], rx, ry, rng)
        photo_polylines.append(line)
        d_line = _prep_polyline(d_xs[idx], d_cy[idx], d_widths[idx] / 2,
                                d_heights[idx] / 2, _rng_for(seed, f"edge-{idx}"))
        design_polylines.append(d_line)

        d_mask = _ellipse_mask(d_rows, d_cols, d_xs[idx], d_cy[idx],
                               d_widths[idx] / 2, d_heights[idx] / 2)
        design[d_mask] = np.clip([210, 226, 236] + tooth_tint * 0.5, 0, 255)

        arc_length = float(np.sum(np.hypot(*np.diff(line, axis=0).T)))
        measurements.append({
            "region_id": region_id,
            "crown_width_px": round(float(widths[idx]), 4),
            "crown_height_px": round(float(heights[idx]), 4),
            "prep_arc_length_px": round(arc_length, 4),
            "center_xy": [round(float(xs[idx]), 4), round(float(cy[idx]), 4)],
        })
        region_records.append({"region_id": region_id,
                               "tooth_code": f"T{region_id:02d}",
                               "polyline_point_count": int(line.shape[0])})

        photo_landmarks.append([xs[idx] - rx, cy[idx]])
        photo_landmarks.append([xs[idx] + rx, cy[idx]])
        photo_landmarks.append([xs[idx], cy[idx] - ry])
        design_landmarks.append([d_xs[idx] - d_widths[idx] / 2, d_cy[idx]])
        design_landmarks.append([d_xs[idx] + d_widths[idx] / 2, d_cy[idx]])
        design_landmarks.append([d_xs[idx], d_cy[idx] - d_heights[idx] / 2])

    edge_mask = rasterize_polylines(photo_polylines, (rows, cols),
                                    params.edge_thickness,
                                    labels=[i + 1 for i in range(params.tooth_count)])
    # 锐利边缘：在照片上画一条高对比暗线，保证边缘清晰可提取。
    edge_pixels = edge_mask > 0
    photo[edge_pixels] = np.clip(photo[edge_pixels] * 0.35 + 40, 0, 255)
    design_edge = rasterize_polylines(design_polylines, (d_rows, d_cols),
                                      params.edge_thickness,
                                      labels=[i + 1 for i in range(params.tooth_count)])
    design[design_edge > 0] = (60, 90, 130)

    noise = rng.normal(0, params.noise_sigma, photo.shape)
    photo = np.clip(np.rint(photo + noise), 0, 255).astype(np.uint8)
    design = np.clip(np.rint(design), 0, 255).astype(np.uint8)

    design_landmarks = np.asarray(design_landmarks, dtype=np.float64)
    photo_landmarks = np.asarray(photo_landmarks, dtype=np.float64)
    # 用两套对应点本身定义“真值仿射”，保证真值与生成坐标严格一致。
    from .geometry import affine_fit
    true_affine = affine_fit(design_landmarks, photo_landmarks)

    truth = {
        "seed": seed,
        "params": params.__dict__,
        "prep_polylines_photo": [np.round(p, 4).tolist() for p in photo_polylines],
        "prep_polylines_design": [np.round(p, 4).tolist() for p in design_polylines],
        "measurements": measurements,
        "regions": region_records,
        "landmarks_design_xy": np.round(design_landmarks, 4).tolist(),
        "landmarks_photo_xy": np.round(photo_landmarks, 4).tolist(),
        "true_affine_design_to_photo": np.round(true_affine, 8).tolist(),
    }
    return SyntheticSample(photo, design, edge_mask, design_edge, design_landmarks,
                           photo_landmarks, true_affine, truth)
