"""固定种子样本生成器。

产出（每个样本一个目录）：
- fabric.png        : 布面灰度输入（正常织纹 + 周期性斜条纹 + 人工疵点），uint8
- defect_mask.png   : 疵点掩码（0/255）
- reference.png     : 无条纹、无疵点的织纹参考图（独立基准），uint8
- stripe_params.json: 条纹注入真值（DFT 频点、周期、方向、幅值、谐波、种子、疵点）

条纹频率向量直接取 DFT 整数 bin ``(ky, kx)``，保证真值与谱线严格对齐、
可被检测链路逐 bin 核对；周期与方向由 ``fourier.period_angle_from_bins``
用与检测器完全相同的约定导出。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .fourier import period_angle_from_bins
from .imaging import ensure_dir, save_gray_u8, save_mask_png, save_json


# 多周期/多方向检验样本的整数频点向量（ky 行频 bin, kx 列频 bin）
BATCH_FREQ_VECTORS: List[Tuple[int, int, str]] = [
    (32, 0, "水平条纹 T=16"),
    (0, -42, "垂直条纹 T≈12.2"),
    (29, -22, "主样本同款斜纹 T≈14.1 α≈37.2"),
    (18, 30, "斜纹 T≈14.6 α≈121"),
    (44, 14, "密斜纹 T≈11.1 α≈162"),
    (-12, -40, "斜纹 T≈12.3 α≈106.7"),
    (-20, 26, "斜纹 T≈15.6 α≈52"),
    (16, 12, "疏斜纹 T=25.6 α≈143"),
]

PRIMARY_FREQ_VECTOR: Tuple[int, int] = (29, -22)


def woven_base(size: int, rng: np.random.Generator) -> np.ndarray:
    """生成模拟机织布面灰度基底：平纹经纬交织 + 慢变明暗 + 噪声。"""
    n = size
    x = np.arange(n, dtype=np.float64)[None, :]
    y = np.arange(n, dtype=np.float64)[:, None]

    warp = np.cos(2.0 * np.pi * x / 4.0)
    weft = np.cos(2.0 * np.pi * y / 4.0)
    checker = (((x // 2) + (y // 2)) % 2).astype(np.float64)
    weave = np.where(checker == 0.0, 7.0 * warp, 7.0 * weft)

    amplitude_mod = 1.0 + 0.12 * np.sin(2.0 * np.pi * (x + y) / 64.0)
    slow_shade = 6.0 * np.sin(2.0 * np.pi * (0.008 * x + 0.005 * y) + 1.3)
    fiber_noise = rng.normal(0.0, 2.2, size=(n, n))

    base = 128.0 + weave * amplitude_mod + slow_shade + fiber_noise
    return base


def stripe_field(
    size: int,
    ky: int,
    kx: int,
    amplitude: float,
    harmonic_amplitudes: Optional[Dict[int, float]] = None,
    harmonic_phases: Optional[Dict[int, float]] = None,
) -> np.ndarray:
    """按 DFT 整数频点向量合成加性周期斜条纹（含可选谐波）。"""
    n = size
    y = np.arange(n, dtype=np.float64)[:, None]
    x = np.arange(n, dtype=np.float64)[None, :]
    phase = 2.0 * np.pi * (ky * y / n + kx * x / n)
    field = amplitude * np.cos(phase)
    harmonic_amplitudes = harmonic_amplitudes or {2: 0.35 * amplitude}
    harmonic_phases = harmonic_phases or {2: 0.7}
    for order, amp in harmonic_amplitudes.items():
        if amp <= 0:
            continue
        ph = harmonic_phases.get(order, 0.0)
        field = field + amp * np.cos(order * phase + ph)
    return field


def _irregular_blob_mask(
    shape: Tuple[int, int],
    center: Tuple[float, float],
    radius: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """由主椭圆 + 若干重叠圆组成不规则疵点斑块。"""
    h, w = shape
    cy, cx = center
    mask = np.zeros(shape, dtype=bool)
    ry = radius * rng.uniform(0.85, 1.15)
    rx = radius * rng.uniform(0.85, 1.2)
    yy, xx = np.mgrid[0:h, 0:w]
    ellipse = ((yy - cy) / ry) ** 2 + ((xx - cx) / rx) ** 2 <= 1.0
    mask |= ellipse
    for _ in range(int(rng.integers(2, 5))):
        angle = rng.uniform(0, 2 * np.pi)
        offset = radius * rng.uniform(0.35, 0.8)
        sub_cy = cy + np.sin(angle) * offset
        sub_cx = cx + np.cos(angle) * offset
        sub_r = radius * rng.uniform(0.35, 0.65)
        mask |= (yy - sub_cy) ** 2 + (xx - sub_cx) ** 2 <= sub_r ** 2
    return mask


def _scratch_mask(
    shape: Tuple[int, int],
    center: Tuple[float, float],
    length: float,
    width: float,
    angle_deg: float,
) -> np.ndarray:
    """沿指定方向的细长划痕（到线段距离 <= 半宽）。"""
    h, w = shape
    cy, cx = center
    angle = np.deg2rad(angle_deg)
    dy, dx = np.sin(angle), np.cos(angle)
    half = length / 2.0
    y0, x0 = cy - dy * half, cx - dx * half
    y1, x1 = cy + dy * half, cx + dx * half
    yy, xx = np.mgrid[0:h, 0:w]
    vx, vy = x1 - x0, y1 - y0
    length_sq = vx * vx + vy * vy
    t = np.clip(((xx - x0) * vx + (yy - y0) * vy) / max(length_sq, 1e-9), 0.0, 1.0)
    proj_x = x0 + t * vx
    proj_y = y0 + t * vy
    distance = np.hypot(xx - proj_x, yy - proj_y)
    taper = np.sin(np.pi * t) ** 0.5
    return distance <= (width / 2.0) * (0.6 + 0.4 * taper)


@dataclass
class GeneratedSample:
    sample_id: str
    fabric: np.ndarray       # uint8 H×W
    reference: np.ndarray    # uint8 H×W
    mask: np.ndarray         # bool H×W
    params: dict


def generate_sample(
    sample_id: str,
    out_dir: str,
    seed: int,
    size: int = 512,
    freq_vector: Tuple[int, int] = PRIMARY_FREQ_VECTOR,
    stripe_amplitude: float = 26.0,
    harmonic2_amplitude: Optional[float] = 9.0,
    defect_count: int = 3,
) -> GeneratedSample:
    """生成并落盘一个完整样本目录。"""
    ensure_dir(out_dir)
    rng = np.random.default_rng(seed)
    ky, kx = int(freq_vector[0]), int(freq_vector[1])
    period, angle = period_angle_from_bins(ky, kx, size, size)

    base = woven_base(size, rng)
    harmonic_amplitudes = {2: harmonic2_amplitude} if harmonic2_amplitude else {}
    harmonic_phases = {order: (0.7 if order == 2 else 0.0)
                       for order in harmonic_amplitudes}
    stripe = stripe_field(size, ky, kx, stripe_amplitude,
                          harmonic_amplitudes=harmonic_amplitudes,
                          harmonic_phases=harmonic_phases)

    h = w = size
    yy, xx = np.mgrid[0:h, 0:w]
    mask = np.zeros((h, w), dtype=bool)
    defect_records: List[dict] = []
    defect_delta = np.zeros((h, w), dtype=np.float64)

    margin = int(min(72, max(24, size * 0.14)))
    centers: List[Tuple[float, float]] = []

    def pick_center() -> Tuple[float, float]:
        for _ in range(60):
            cy = float(rng.uniform(margin, h - margin))
            cx = float(rng.uniform(margin, w - margin))
            min_sep = min(90.0, size * 0.22)
            if all((cy - py) ** 2 + (cx - px) ** 2 > (min_sep ** 2) for py, px in centers):
                centers.append((cy, cx))
                return cy, cx
        center = (float(rng.uniform(margin, h - margin)),
                  float(rng.uniform(margin, w - margin)))
        centers.append(center)
        return center

    # 疵点 1：深色油污/缺经斑块
    cy, cx = pick_center()
    radius_dark = float(rng.integers(20, 29))
    dark_mask = _irregular_blob_mask((h, w), (cy, cx), radius_dark, rng)
    dark_contrast = float(rng.integers(32, 46))
    mask |= dark_mask
    defect_delta[dark_mask] -= dark_contrast
    defect_records.append({
        "type": "dark_blob", "center_yx": [round(cy, 1), round(cx, 1)],
        "radius_px": round(radius_dark, 1), "contrast_gray": -dark_contrast,
        "pixel_count": int(dark_mask.sum()),
    })

    # 疵点 2：亮色结粒/纬缩斑块
    if defect_count >= 2:
        cy, cx = pick_center()
        radius_light = float(rng.integers(24, 38))
        light_mask = _irregular_blob_mask((h, w), (cy, cx), radius_light, rng)
        light_contrast = float(rng.integers(28, 40))
        mask |= light_mask
        defect_delta[light_mask] += light_contrast
        defect_records.append({
            "type": "light_blob", "center_yx": [round(cy, 1), round(cx, 1)],
            "radius_px": round(radius_light, 1), "contrast_gray": light_contrast,
            "pixel_count": int(light_mask.sum()),
        })

    # 疵点 3：细长划痕/断纱
    if defect_count >= 3:
        cy, cx = pick_center()
        length = float(rng.integers(52, 92))
        width = float(rng.integers(2, 4))
        scratch_angle = float(rng.uniform(0, 180))
        scratch_mask = _scratch_mask((h, w), (cy, cx), length, width, scratch_angle)
        scratch_contrast = float(rng.integers(42, 62))
        mask |= scratch_mask
        defect_delta[scratch_mask] -= scratch_contrast
        defect_records.append({
            "type": "scratch", "center_yx": [round(cy, 1), round(cx, 1)],
            "length_px": round(length, 1), "width_px": round(width, 1),
            "angle_deg": round(scratch_angle, 2), "contrast_gray": -scratch_contrast,
            "pixel_count": int(scratch_mask.sum()),
        })

    fabric_float = base + defect_delta + stripe
    fabric = np.clip(np.round(fabric_float), 0, 255).astype(np.uint8)
    reference = np.clip(np.round(base), 0, 255).astype(np.uint8)

    save_gray_u8(fabric, os.path.join(out_dir, "fabric.png"))
    save_gray_u8(reference, os.path.join(out_dir, "reference.png"))
    save_mask_png(mask, os.path.join(out_dir, "defect_mask.png"))

    params = {
        "sample_id": sample_id,
        "seed": seed,
        "size_yx": [size, size],
        "bit_depth": 8,
        "value_range": [0, 255],
        "generator": "fabric_inspect.generator.generate_sample (fixed seed)",
        "angle_convention": (
            "条纹线方向角 alpha∈[0,180) 为相对图像 x 轴(列向右)向 y 轴(行向下)顺时针夹角; "
            "phase=2*pi*(ky*y+kx*x)/N; alpha=atan2(kx,-ky) mod 180; T=N/hypot(ky,kx)"
        ),
        "stripe_truth": {
            "freq_bins_signed_yx": [ky, kx],
            "freq_cycles_per_px_yx": [ky / size, kx / size],
            "period_px": round(period, 6),
            "angle_deg": round(angle, 6),
            "amplitude_fundamental_gray": stripe_amplitude,
            "harmonics": [
                {"order": order, "amplitude_gray": amp,
                 "phase_rad": harmonic_phases.get(order, 0.0)}
                for order, amp in sorted(harmonic_amplitudes.items())
            ],
            "injection": "additive sinusoidal stripe on grayscale uint8 canvas",
        },
        "defects": defect_records,
        "mask_pixel_count": int(mask.sum()),
        "files": {
            "fabric": "fabric.png",
            "reference": "reference.png",
            "mask": "defect_mask.png",
            "params": "stripe_params.json",
        },
    }
    save_json(params, os.path.join(out_dir, "stripe_params.json"))
    return GeneratedSample(sample_id, fabric, reference, mask, params)


def generate_dataset(root: str, master_seed: int = 20261205, size: int = 512,
                     batch_vectors: Optional[Sequence[Tuple[int, int, str]]] = None) -> dict:
    """生成主样本与多周期/方向批次样本，并写数据集清单。"""
    data_dir = os.path.join(root, "data")
    primary_dir = os.path.join(data_dir, "primary")
    batch_dir = os.path.join(data_dir, "batch")

    primary = generate_sample(
        "primary", primary_dir, seed=master_seed, size=size,
        freq_vector=PRIMARY_FREQ_VECTOR,
        stripe_amplitude=26.0, harmonic2_amplitude=9.0,
    )

    vectors = list(batch_vectors or BATCH_FREQ_VECTORS)
    manifest = {
        "master_seed": master_seed,
        "size": size,
        "primary": {
            "sample_id": "primary",
            "dir": os.path.relpath(primary_dir, root),
            "seed": master_seed,
            "stripe_truth": primary.params["stripe_truth"],
        },
        "batch": [],
    }
    for index, (ky, kx, label) in enumerate(vectors):
        sample_id = f"sample_{index:02d}"
        sample_dir = os.path.join(batch_dir, sample_id)
        seed = master_seed + 1009 * (index + 1)
        amplitude = 24.0 + 2.0 * (index % 3)
        h2 = round(0.35 * amplitude, 2)
        sample = generate_sample(
            sample_id, sample_dir, seed=seed, size=size,
            freq_vector=(ky, kx), stripe_amplitude=amplitude,
            harmonic2_amplitude=h2,
        )
        manifest["batch"].append({
            "sample_id": sample_id,
            "label": label,
            "dir": os.path.relpath(sample_dir, root),
            "seed": seed,
            "stripe_truth": sample.params["stripe_truth"],
        })

    save_json(manifest, os.path.join(data_dir, "manifest.json"))
    return manifest
