"""被印章遮断笔画的局部墨迹重建。

- 可见笔画：从扫描图按 Lab 明度软提取原墨迹（保留原始粗细、端点与渗化）；
- 遮断段：沿 crossing 给出的方向场中心线，在两侧接触点之间插值绘制同粗细
  手写墨迹带（轻微粗细变化与抖动），与两侧断裂端点重叠衔接；
- 输出去除印章后可辨认的巡检文字图像与最终文字掩膜，并统计断裂数/疑似误删笔画。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .imaging import close_mask, dilate, resample_polyline
from .strokes import paint_polyline

INK_COLOR = (30, 28, 26)


@dataclass
class Reconstruction:
    text_image: np.ndarray          # uint8 RGB 白底重建文字
    text_mask: np.ndarray           # bool 最终文字掩膜
    text_rgba: Image.Image          # RGBA 文字层
    break_count: int
    suspected_deleted_strokes: int
    track_coverage: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def _ink_alpha_from_L(L: np.ndarray) -> np.ndarray:
    """纸面 L*~94、墨迹 L*~12，线性映射为墨迹不透明度。"""
    return np.clip((96.0 - L) / 78.0, 0.0, 1.0).astype(np.float32)


def _profile_coverage(mask: np.ndarray, x: float, y: float, angle_deg: float, half_w: int) -> float:
    import math

    h, w = mask.shape
    nx = -math.sin(math.radians(angle_deg))
    ny = math.cos(math.radians(angle_deg))
    hit = 0
    total = 0
    for k in range(-half_w, half_w + 1):
        px = int(round(x + k * nx))
        py = int(round(y + k * ny))
        if 0 <= px < w and 0 <= py < h:
            total += 1
            if mask[py, px]:
                hit += 1
    return hit / max(total, 1)


def reconstruct_text(
    scan: np.ndarray,
    seg,
    crossing,
    *,
    seed: int = 20261205,
) -> Reconstruction:
    h, w = scan.shape[:2]
    L = seg.feats["L"]
    text_gate = seg.text_mask_init

    # ---- 1. 原始可见墨迹（中性墨色，门控外扩 1px 覆盖扫描模糊边缘，
    #         并按 Lab 明度保留墨色浓淡）
    vis_gate = dilate(text_gate, radius=1)
    ink_L_a = _ink_alpha_from_L(L)
    ink_a = vis_gate.astype(np.float32) * np.clip(0.70 + 0.30 * ink_L_a, 0.0, 1.0)
    base = np.full((h, w, 3), 255.0, dtype=np.float32)
    for c in range(3):
        base[..., c] = 255.0 * (1.0 - ink_a) + INK_COLOR[c] * ink_a
    text_img = np.clip(base, 0, 255).astype(np.uint8)
    text_rgba = Image.fromarray(text_img, mode="RGB").convert("RGBA")

    # ---- 2. 沿方向场插值重建遮断段
    recon_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(recon_layer)
    track_cov: list[dict[str, Any]] = []
    break_total = 0
    suspected = 0

    for ti, track in enumerate(crossing.tracks):
        pts = np.asarray(track["centerline_px"], dtype=np.float64)
        if pts.shape[0] < 2:
            continue
        width = float(track.get("width_px", 8.0))
        status = track.get("status", "paired")
        alpha = 242 if status == "paired" else (215 if status == "one_sided" else 205)
        rng = random.Random(seed + 1000 + ti)
        dense = resample_polyline(pts, spacing=2.0)
        # 与原笔画一致的圆头/粗细变化绘制
        paint_polyline(
            rdraw, dense, width=width + 0.6, fill=INK_COLOR + (alpha,),
            rng=rng, wobble=0.55, width_var=0.10, spacing=2.0,
        )
        # 端点圆头加强，保证与两侧断裂端点同宽衔接
        for endpoint in (dense[0], dense[-1]):
            r = (width + 0.6) * 0.5
            rdraw.ellipse([endpoint[0] - r, endpoint[1] - r,
                           endpoint[0] + r, endpoint[1] + r], fill=INK_COLOR + (alpha,))

    # 墨迹颗粒调制（仅影响已绘制 alpha）
    ra = np.asarray(recon_layer, dtype=np.uint8).copy()
    if ra[..., 3].max() > 0:
        nrng = np.random.default_rng(seed + 4242)
        grain = nrng.normal(1.0, 0.045, ra[..., 3].shape).astype(np.float32)
        ra[..., 3] = np.clip(ra[..., 3].astype(np.float32) * grain, 0, 255).astype(np.uint8)
    recon_layer = Image.fromarray(ra, mode="RGBA")
    text_rgba.alpha_composite(recon_layer)
    text_image = np.asarray(text_rgba.convert("RGB"), dtype=np.uint8)
    gray = np.asarray(text_rgba.convert("L"), dtype=np.uint8)
    text_mask = gray < 185
    # 并入交叉区方向场归属为文字的像素，保证章下笔画段完整
    text_mask = text_mask | crossing.cross_text_mask
    text_mask = close_mask(text_mask, radius=1)

    # ---- 3. 沿轨道统计断裂与覆盖
    for ti, track in enumerate(crossing.tracks):
        pts = np.asarray(track["centerline_px"], dtype=np.float64)
        if pts.shape[0] < 2:
            continue
        dense = resample_polyline(pts, spacing=2.0)
        phi = float(track.get("direction_deg", 0.0))
        half_w = int(math_ceil(float(track.get("width_px", 8.0)) * 0.5 + 1.0))
        cov = np.array([_profile_coverage(text_mask, x, y, phi, half_w) for x, y in dense],
                       dtype=np.float32)
        # 滑动平滑
        k = np.ones(3, dtype=np.float32) / 3.0
        cov_s = np.convolve(np.pad(cov, 1, mode="edge"), k, mode="valid")[: cov.size]
        missing = cov_s < 0.55
        breaks = 0
        run = 0
        for m in missing:
            if m:
                run += 1
            else:
                if run >= 5:
                    breaks += 1
                run = 0
        if run >= 5:
            breaks += 1
        break_total += breaks
        mean_cov = float(cov_s.mean())
        conf = track.get("confidence")
        unresolved = track.get("status") == "interior_unresolved"
        is_suspect = unresolved or (conf is not None and conf < 0.75) or mean_cov < 0.70 or breaks > 0
        if is_suspect:
            suspected += 1
        track_cov.append({
            "track_id": track["track_id"],
            "status": track.get("status"),
            "coverage_mean": round(mean_cov, 4),
            "breaks": breaks,
            "confidence": conf,
            "suspected_missing": bool(is_suspect),
        })

    metrics = {
        "reconstructed_break_count": int(break_total),
        "suspected_deleted_strokes": int(suspected),
        "text_mask_pixels": int(text_mask.sum()),
        "text_coverage": round(float(text_mask.mean()), 6),
        "track_coverage": track_cov,
    }
    return Reconstruction(
        text_image=text_image,
        text_mask=text_mask,
        text_rgba=text_rgba,
        break_count=int(break_total),
        suspected_deleted_strokes=int(suspected),
        track_coverage=track_cov,
        metrics=metrics,
    )


def math_ceil(x: float) -> int:
    import math

    return int(math.ceil(x))


def _clean_text_mask(mask: np.ndarray) -> np.ndarray:
    from .imaging import open_mask

    return open_mask(mask, radius=1)
