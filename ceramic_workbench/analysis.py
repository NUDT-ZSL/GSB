"""白平衡、反光抑制、分区取色和离散度分析。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .attribution import AttributionConfig, attribute
from .color import (
    delta_e_00_scalar,
    hue_angle_deg,
    lab_dispersion,
    linear_rgb_to_lab,
    linear_to_srgb,
    srgb_to_linear_rgb,
)
from .models import (
    LIGHT_NAMES,
    NEUTRAL_LIGHT,
    AnalysisResult,
    RegionResult,
    SampleInput,
)


@dataclass(frozen=True)
class AnalysisConfig:
    delta_e_limit: float = 3.2
    repair_dilation: int = 2
    l_std_limit: float = 4.0
    residual_limit: float = 0.010
    eps: float = 1e-8

    def attribution_config(self) -> AttributionConfig:
        return AttributionConfig(delta_e_limit=self.delta_e_limit)


@dataclass
class RegionArtifacts:
    region_id: int
    highlight_mask: np.ndarray
    repair_mask: np.ndarray
    residual_mask: np.ndarray
    fit_linear: np.ndarray
    fit_luminance: np.ndarray
    coverage: float
    residual_score: float
    l_std_before: float
    l_std_after: float


def _as_linear_rgb(image: np.ndarray) -> np.ndarray:
    image = np.asarray(image)
    if image.dtype == np.uint8:
        return srgb_to_linear_rgb(image.astype(np.float64) / 255.0)
    image = image.astype(np.float64)
    if np.any(image > 1.5):
        image = image / 255.0
    return srgb_to_linear_rgb(np.clip(image, 0.0, 1.0))


def _binary_dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.astype(bool, copy=True)
    out = mask.astype(bool, copy=True)
    h, w = out.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == 0 and dy == 0:
                continue
            shifted = np.zeros_like(out)
            ys0, ys1 = max(0, dy), min(h, h + dy)
            xs0, xs1 = max(0, dx), min(w, w + dx)
            yd0, yd1 = max(0, -dy), min(h, h - dy)
            xd0, xd1 = max(0, -dx), min(w, w - dx)
            shifted[yd0:yd1, xd0:xd1] = out[ys0:ys1, xs0:xs1]
            out |= shifted
    return out


def _binary_erode(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.astype(bool, copy=True)
    return ~_binary_dilate(~mask.astype(bool), radius)


def _box_blur(array: np.ndarray, radius: int) -> np.ndarray:
    array = np.asarray(array, dtype=np.float64)
    if radius <= 0:
        return array.copy()
    size = 2 * radius + 1
    padded = np.pad(array, radius, mode="reflect")
    integral = np.pad(padded, ((1, 0), (1, 0)), mode="constant")
    integral = np.cumsum(np.cumsum(integral, axis=0), axis=1)
    window = (
        integral[size:, size:]
        - integral[:-size, size:]
        - integral[size:, :-size]
        + integral[:-size, :-size]
    )
    return window / float(size * size)


def luminance(linear_rgb: np.ndarray) -> np.ndarray:
    rgb = np.asarray(linear_rgb, dtype=np.float64)
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def estimate_white_balance(
    images_srgb: dict[str, np.ndarray],
    object_mask: np.ndarray,
    region_mask: np.ndarray,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """以中性光图的未上釉胎体为参考，估计逐光源线性 RGB 增益。"""
    missing = [name for name in LIGHT_NAMES if name not in images_srgb]
    if missing:
        raise ValueError("缺少光源图：" + "、".join(missing))

    shapes = {np.asarray(images_srgb[name]).shape[:2] for name in LIGHT_NAMES}
    if len(shapes) != 1:
        raise ValueError("暖光、冷光、中性光图像尺寸不一致。")
    shape = next(iter(shapes))
    if object_mask.shape[:2] != shape or region_mask.shape[:2] != shape:
        raise ValueError(f"掩码与图像尺寸不符：图像 {shape[1]}×{shape[0]}，器型掩码 {object_mask.shape[1]}×{object_mask.shape[0]}，釉色掩码 {region_mask.shape[1]}×{region_mask.shape[0]}。")

    object_mask = np.asarray(object_mask, dtype=bool)
    glaze_mask = np.asarray(region_mask) > 0
    body_mask = _binary_erode(object_mask, 2) & ~_binary_dilate(glaze_mask, 3)
    if int(body_mask.sum()) < 40:
        body_mask = _binary_erode(object_mask, 1) & ~glaze_mask
    if int(body_mask.sum()) < 20:
        raise ValueError("器型掩码扣除釉色分区后没有足够的胎体像素用于白平衡。")

    linear_images = {name: _as_linear_rgb(images_srgb[name]) for name in LIGHT_NAMES}
    body_refs: dict[str, np.ndarray] = {}
    for name in LIGHT_NAMES:
        pixels = linear_images[name][body_mask]
        lum = luminance(pixels)
        keep = lum <= np.percentile(lum, 88.0)
        if int(keep.sum()) < 20:
            keep = np.ones_like(lum, dtype=bool)
        body_refs[name] = np.median(pixels[keep], axis=0)

    target = body_refs[NEUTRAL_LIGHT]
    gains: dict[str, np.ndarray] = {}
    for name in LIGHT_NAMES:
        if name == NEUTRAL_LIGHT:
            gains[name] = np.ones(3, dtype=np.float64)
        else:
            gains[name] = np.clip(target / np.maximum(body_refs[name], 1e-6), 0.45, 2.4)
    return gains, body_refs


def apply_white_balance(
    images_srgb: dict[str, np.ndarray],
    gains: dict[str, np.ndarray],
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    corrected: dict[str, np.ndarray] = {}
    corrected_srgb8: dict[str, np.ndarray] = {}
    for name in LIGHT_NAMES:
        linear = _as_linear_rgb(images_srgb[name])
        corrected[name] = linear * np.asarray(gains[name], dtype=np.float64)[None, None, :]
        corrected_srgb8[name] = np.rint(np.clip(linear_to_srgb(corrected[name]), 0.0, 1.0) * 255.0).astype(np.uint8)
    return corrected, corrected_srgb8


def _fit_diffuse_surface(
    unified: np.ndarray,
    region: np.ndarray,
    exclude: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, bool]:
    """按分区做二次曲面拟合，得到解析漫反射引导分量。"""
    h, w = region.shape
    ys, xs = np.nonzero(region)
    if len(xs) < 24:
        fit = np.zeros_like(unified)
        fit[region] = unified[region]
        return fit, luminance(fit), False

    x0, x1 = float(xs.min()), float(xs.max())
    y0, y1 = float(ys.min()), float(ys.max())
    x_scale = max(x1 - x0, 1.0)
    y_scale = max(y1 - y0, 1.0)
    xn = (xs - x0) / x_scale * 2.0 - 1.0
    yn = (ys - y0) / y_scale * 2.0 - 1.0
    design = np.column_stack([np.ones_like(xn), xn, yn, xn * yn, xn * xn, yn * yn])
    flat_region = region[ys, xs]
    flat_exclude = exclude[ys, xs]
    keep = flat_region & ~flat_exclude
    if int(keep.sum()) < 24:
        keep = flat_region

    fit = np.zeros_like(unified)
    fit_region = np.zeros((len(xs), 3), dtype=np.float64)
    for channel in range(3):
        target = unified[ys, xs, channel]
        local_keep = keep.copy()
        coef = np.zeros(design.shape[1], dtype=np.float64)
        for _ in range(2):
            if int(local_keep.sum()) < design.shape[1] * 2:
                break
            coef, *_ = np.linalg.lstsq(design[local_keep], target[local_keep], rcond=None)
            residual = np.abs(target - design @ coef)
            limit = np.percentile(residual[keep], 88.0)
            local_keep = keep & (residual <= max(limit, 1e-5))
        fit_region[:, channel] = design @ coef
    fit[ys, xs] = np.clip(fit_region, 0.0, None)
    return fit, luminance(fit), True


def _region_detection(
    corrected: dict[str, np.ndarray],
    region: np.ndarray,
    unified_base: np.ndarray,
) -> tuple[np.ndarray, float, np.ndarray]:
    lums = np.stack([luminance(corrected[name]) for name in LIGHT_NAMES], axis=0)
    max_lum = np.max(lums, axis=0)
    min_lum = np.min(lums, axis=0)
    median_lum = np.median(lums, axis=0)
    spread_rel = (max_lum - min_lum) / np.maximum(median_lum, 0.008)

    region_values = median_lum[region]
    baseline = float(np.percentile(region_values, 35.0))
    if baseline <= 1e-5:
        baseline = float(np.median(region_values) + 1e-5)
    local_background = _box_blur(median_lum, 9)
    local_background = np.maximum(local_background, baseline * 0.72)
    excess_med = median_lum / baseline - 1.0
    excess_local = median_lum / np.maximum(local_background, 1e-6) - 1.0
    excess_max_local = max_lum / np.maximum(local_background, 1e-6) - 1.0

    rgb_span = np.max(unified_base, axis=2) - np.min(unified_base, axis=2)
    low_lum_selector = region & (median_lum <= np.percentile(region_values, 65.0))
    base_chroma = float(np.median(rgb_span[low_lum_selector])) if np.any(low_lum_selector) else 0.0
    low_chroma = rgb_span < max(0.006, 0.68 * base_chroma)

    raw_candidate = region & (
        ((excess_local > 0.032) & (low_chroma | (spread_rel > 0.015)))
        | (
            (excess_max_local > 0.055)
            & (spread_rel > 0.030)
            & (low_chroma | (excess_med > 0.045))
        )
    )
    smooth = _box_blur(raw_candidate.astype(np.float64), 1)
    core = region & (smooth >= 0.50) & raw_candidate
    core = _binary_dilate(core, 1) & region
    area = max(int(region.sum()), 1)
    coverage = float(core.sum() / area)
    return core, coverage, spread_rel


def _dispersion_for_region(
    raw_linear: dict[str, np.ndarray],
    corrected: dict[str, np.ndarray],
    region: np.ndarray,
    invalid: np.ndarray,
) -> tuple[float, float, list[np.ndarray], list[np.ndarray]]:
    valid = region & ~invalid
    if int(valid.sum()) < 3:
        valid = region
    raw_labs = []
    corrected_labs = []
    for name in LIGHT_NAMES:
        raw_labs.append(linear_rgb_to_lab(np.mean(raw_linear[name][valid], axis=0)))
        corrected_labs.append(linear_rgb_to_lab(np.mean(corrected[name][valid], axis=0)))
    return (
        lab_dispersion(np.asarray(raw_labs)),
        lab_dispersion(np.asarray(corrected_labs)),
        raw_labs,
        corrected_labs,
    )


def _l_gradient(lab: np.ndarray, thickness: np.ndarray, region: np.ndarray) -> tuple[float, float, float]:
    t = np.asarray(thickness[region], dtype=np.float64)
    if t.size < 3 or float(np.var(t)) < 1e-10:
        return 0.0, 0.0, 0.5
    t = (t - float(t.min())) / max(float(t.max() - t.min()), 1e-8)
    light = np.asarray(lab[..., 0][region], dtype=np.float64)
    t_center = t - t.mean()
    l_center = light - light.mean()
    slope = float(np.mean(t_center * l_center) / max(np.mean(t_center**2), 1e-12))
    corr = float(np.corrcoef(t, light)[0, 1]) if np.std(light) > 1e-8 else 0.0
    if not np.isfinite(corr):
        corr = 0.0
    return slope, corr, float(t.mean())


def _confidence(area: int, median_area: float, coverage: float, residual_score: float) -> float:
    area_factor = min(1.0, np.sqrt(max(area, 1) / max(median_area, 1.0)))
    coverage_factor = max(0.30, 1.0 - 2.0 * coverage)
    residual_factor = max(0.25, 1.0 - 20.0 * residual_score)
    return float(np.clip(0.22 + 0.78 * area_factor * coverage_factor * residual_factor, 0.08, 0.99))


def _analyze_region(
    region_id: int,
    sample: SampleInput,
    raw_linear: dict[str, np.ndarray],
    corrected: dict[str, np.ndarray],
    unified_base: np.ndarray,
    thickness_map: np.ndarray,
    median_area: float,
    config: AnalysisConfig,
) -> tuple[RegionResult, RegionArtifacts, list[str]]:
    region = np.asarray(sample.region_mask) == region_id
    area = int(region.sum())
    recipe = np.asarray(sample.recipes[region_id], dtype=np.float64)
    name = sample.region_names.get(region_id, f"分区 {region_id}")
    warnings: list[str] = []
    h, w = region.shape

    if area < 20:
        empty_attr = attribute(
            region_id,
            0.0,
            np.zeros(3),
            0.0,
            0.0,
            0.5,
            0.0,
            0.0,
            0.0,
            0.0,
            config.attribution_config(),
        )
        empty_attr.cause = "分区为空或过小"
        empty_attr.cause_code = "empty_region"
        empty_attr.evidence = ["边界或掩码校验后有效面积不足 20 像素。"]
        empty_attr.needs_rework = False
        empty_attr.needs_reshoot = True
        empty_attr.over_limit = False
        result = RegionResult(
            region_id=region_id,
            name=name,
            area=area,
            area_weight=0.0,
            measured_lab=np.zeros(3),
            recipe_lab=recipe,
            delta_e=0.0,
            delta_lab=np.zeros(3),
            confidence=0.0,
            coverage=0.0,
            residual_score=0.0,
            highlight_pixels=0,
            residual_pixels=0,
            l_std_before=0.0,
            l_std_after=0.0,
            thickness_proxy=0.5,
            l_gradient=0.0,
            l_gradient_correlation=0.0,
            hue_angle_deg=0.0,
            hue_shift_deg=0.0,
            cause=empty_attr.cause,
            cause_code=empty_attr.cause_code,
            evidence=empty_attr.evidence,
            needs_rework=False,
            needs_reshoot=True,
            over_limit=False,
        )
        art = RegionArtifacts(
            region_id,
            np.zeros((h, w), dtype=bool),
            np.zeros((h, w), dtype=bool),
            np.zeros((h, w), dtype=bool),
            np.zeros((h, w, 3), dtype=np.float32),
            np.zeros((h, w), dtype=np.float32),
            0.0,
            0.0,
            0.0,
            0.0,
        )
        return result, art, [f"分区 {region_id} 有效面积过小，已保留占位结果。"]

    core, coverage, spread_rel = _region_detection(corrected, region, unified_base)
    repair_core = _binary_dilate(core, config.repair_dilation) & region
    fit, fit_lum, fit_ok = _fit_diffuse_surface(unified_base, region, repair_core)
    if not fit_ok:
        warnings.append(f"分区 {region_id} 可拟合像素不足，采用分区中值回退。")
        fit[region] = np.median(unified_base[region], axis=0)
        fit_lum = luminance(fit)

    repaired = unified_base.copy()
    repaired[repair_core] = fit[repair_core]
    repaired_lum = luminance(repaired)

    undetected = region & ~repair_core
    residual_candidate = (
        undetected
        & (spread_rel > 0.028)
        & (repaired_lum / np.maximum(fit_lum, config.eps) > 1.065)
    )
    residual_candidate &= _box_blur(residual_candidate.astype(np.float64), 1) >= 0.45
    residual_pixels = int(residual_candidate.sum())
    residual_score = float(residual_pixels / max(area, 1))

    measured_linear = np.mean(repaired[region], axis=0)
    measured_lab = linear_rgb_to_lab(measured_linear)
    delta_lab = measured_lab - recipe
    delta_e = delta_e_00_scalar(measured_lab, recipe)

    l_before = linear_rgb_to_lab(unified_base[region])[..., 0]
    l_after = linear_rgb_to_lab(repaired[region])[..., 0]
    l_std_before = float(np.std(l_before))
    l_std_after = float(np.std(l_after))

    dispersion_before, dispersion_after, raw_labs, corrected_labs = _dispersion_for_region(
        raw_linear, corrected, region, _binary_dilate(core, 1)
    )
    lab_field = linear_rgb_to_lab(repaired)
    l_gradient, l_corr, thickness_proxy = _l_gradient(lab_field, thickness_map, region)
    confidence = _confidence(area, median_area, coverage, residual_score)
    attr = attribute(
        region_id,
        delta_e,
        delta_lab,
        coverage,
        residual_score,
        thickness_proxy,
        l_gradient,
        l_corr,
        hue_angle_deg(delta_lab),
        confidence,
        config.attribution_config(),
    )
    if l_std_after > config.l_std_limit:
        attr.evidence.append(f"反光抑制后亮度标准差 {l_std_after:.2f} 仍高于阈值 {config.l_std_limit:.2f}。")
    if residual_score > config.residual_limit:
        attr.evidence.append(f"残余反光覆盖率 {residual_score:.2%} 高于阈值 {config.residual_limit:.2%}。")

    ref_ab = np.hypot(recipe[1], recipe[2])
    act_ab = np.hypot(measured_lab[1], measured_lab[2])
    if ref_ab > 1e-6 and act_ab > 1e-6:
        cos_h = float(
            np.clip(
                (recipe[1] * measured_lab[1] + recipe[2] * measured_lab[2]) / (ref_ab * act_ab),
                -1.0,
                1.0,
            )
        )
    else:
        cos_h = 1.0
    hue_shift = float(np.degrees(np.arccos(cos_h)))

    total_area = max(int(np.count_nonzero(sample.region_mask)), 1)
    result = RegionResult(
        region_id=region_id,
        name=name,
        area=area,
        area_weight=float(area / total_area),
        measured_lab=measured_lab,
        recipe_lab=recipe.copy(),
        delta_e=float(delta_e),
        delta_lab=delta_lab,
        confidence=confidence,
        coverage=coverage,
        residual_score=residual_score,
        highlight_pixels=int(core.sum()),
        residual_pixels=residual_pixels,
        l_std_before=l_std_before,
        l_std_after=l_std_after,
        thickness_proxy=thickness_proxy,
        l_gradient=l_gradient,
        l_gradient_correlation=l_corr,
        hue_angle_deg=hue_angle_deg(delta_lab),
        hue_shift_deg=hue_shift,
        cause=attr.cause,
        cause_code=attr.cause_code,
        evidence=attr.evidence,
        needs_rework=attr.needs_rework,
        needs_reshoot=attr.needs_reshoot,
        over_limit=attr.over_limit,
        dispersion_before=dispersion_before,
        dispersion_after=dispersion_after,
        raw_labs=raw_labs,
        corrected_labs=corrected_labs,
    )
    art = RegionArtifacts(
        region_id=region_id,
        highlight_mask=core,
        repair_mask=repair_core,
        residual_mask=residual_candidate,
        fit_linear=fit.astype(np.float32),
        fit_luminance=fit_lum.astype(np.float32),
        coverage=coverage,
        residual_score=residual_score,
        l_std_before=l_std_before,
        l_std_after=l_std_after,
    )
    return result, art, warnings


def _thickness_map(region_mask: np.ndarray) -> np.ndarray:
    h, w = region_mask.shape
    yy, _ = np.mgrid[0:h, 0:w]
    valid = region_mask > 0
    if not np.any(valid):
        return np.full((h, w), 0.5, dtype=np.float64)
    y0, y1 = np.percentile(yy[valid], [2.0, 98.0])
    if y1 <= y0:
        return np.full((h, w), 0.5, dtype=np.float64)
    return np.clip((yy - y0) / (y1 - y0), 0.0, 1.0)


def analyze_sample(
    sample: SampleInput,
    config: AnalysisConfig | None = None,
) -> tuple[AnalysisResult, dict[int, RegionArtifacts]]:
    config = config or AnalysisConfig()
    region_ids = sorted(int(v) for v in np.unique(sample.region_mask) if int(v) > 0)
    missing_recipes = [rid for rid in region_ids if rid not in sample.recipes]
    if missing_recipes:
        raise ValueError("缺少分区配方参考色：" + "、".join(str(v) for v in missing_recipes))

    gains, _ = estimate_white_balance(sample.images_srgb, sample.object_mask, sample.region_mask)
    corrected, corrected_srgb8 = apply_white_balance(sample.images_srgb, gains)
    raw_linear = {name: _as_linear_rgb(sample.images_srgb[name]) for name in LIGHT_NAMES}
    unified_base = np.median(np.stack([corrected[name] for name in LIGHT_NAMES], axis=0), axis=0)
    thickness_map = _thickness_map(sample.region_mask)
    areas = [int(np.count_nonzero(sample.region_mask == rid)) for rid in region_ids]
    median_area = float(np.median(areas)) if areas else 1.0

    results: dict[int, RegionResult] = {}
    artifacts: dict[int, RegionArtifacts] = {}
    warnings: list[str] = []
    for rid in region_ids:
        result, art, region_warnings = _analyze_region(
            rid,
            sample,
            raw_linear,
            corrected,
            unified_base,
            thickness_map,
            median_area,
            config,
        )
        results[rid] = result
        artifacts[rid] = art
        warnings.extend(region_warnings)

    unified = unified_base.copy()
    highlight_mask = np.zeros(sample.region_mask.shape, dtype=bool)
    residual_mask = np.zeros(sample.region_mask.shape, dtype=bool)
    repaired_mask = np.zeros(sample.region_mask.shape, dtype=bool)
    for rid, art in artifacts.items():
        unified[art.repair_mask] = art.fit_linear[art.repair_mask]
        highlight_mask |= art.highlight_mask
        residual_mask |= art.residual_mask
        repaired_mask |= art.repair_mask

    analysis = AnalysisResult(
        sample_id=sample.sample_id,
        shape=(int(sample.region_mask.shape[0]), int(sample.region_mask.shape[1])),
        object_mask=np.asarray(sample.object_mask, dtype=bool),
        region_mask=np.asarray(sample.region_mask),
        corrected_linear=corrected,
        corrected_srgb8=corrected_srgb8,
        unified_linear=unified,
        unified_srgb8=np.rint(np.clip(linear_to_srgb(unified), 0.0, 1.0) * 255.0).astype(np.uint8),
        highlight_mask=highlight_mask,
        residual_mask=residual_mask,
        repaired_mask=repaired_mask,
        gains=gains,
        region_results=results,
        pixel_region_owner=np.asarray(sample.region_mask).copy(),
        warnings=warnings,
        threshold_delta_e=config.delta_e_limit,
    )
    return analysis, artifacts


def analyze_region_only(
    region_id: int,
    sample: SampleInput,
    corrected: dict[str, np.ndarray],
    unified_base: np.ndarray,
    thickness_map: np.ndarray,
    median_area: float,
    config: AnalysisConfig,
) -> tuple[RegionResult, RegionArtifacts, list[str]]:
    raw_linear = {name: _as_linear_rgb(sample.images_srgb[name]) for name in LIGHT_NAMES}
    return _analyze_region(
        region_id,
        sample,
        raw_linear,
        corrected,
        unified_base,
        thickness_map,
        median_area,
        config,
    )


def region_median_area(region_mask: np.ndarray) -> float:
    region_ids = sorted(int(v) for v in np.unique(region_mask) if int(v) > 0)
    areas = [int(np.count_nonzero(region_mask == rid)) for rid in region_ids]
    return float(np.median(areas)) if areas else 1.0


def thickness_map_for(region_mask: np.ndarray) -> np.ndarray:
    return _thickness_map(region_mask)


def dispersion_summary(analysis: AnalysisResult) -> dict[str, Any]:
    rows = []
    for rid in sorted(analysis.region_results):
        result = analysis.region_results[rid]
        reduction = 0.0
        if result.dispersion_before > 1e-9:
            reduction = 1.0 - result.dispersion_after / result.dispersion_before
        rows.append(
            {
                "region_id": rid,
                "before": result.dispersion_before,
                "after": result.dispersion_after,
                "reduction": reduction,
            }
        )
    before_mean = float(np.mean([row["before"] for row in rows])) if rows else 0.0
    after_mean = float(np.mean([row["after"] for row in rows])) if rows else 0.0
    reduction_mean = 1.0 - after_mean / before_mean if before_mean > 1e-9 else 0.0
    return {
        "regions": rows,
        "mean_before": before_mean,
        "mean_after": after_mean,
        "mean_reduction": reduction_mean,
        "substantial_drop": bool(after_mean < before_mean * 0.5),
    }

